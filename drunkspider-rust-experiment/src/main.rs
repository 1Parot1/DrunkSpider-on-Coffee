use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::env;
use std::ffi::OsString;
use std::fs;
use std::io::{self, BufRead, Cursor, Write};
#[cfg(unix)]
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::rc::Rc;

use icu_casemap::CaseMapper;
use icu_normalizer::ComposingNormalizerBorrowed;

mod map;
mod suggestions;
#[path = "../../scripts/unicode-experiment/src/width_subset.rs"]
mod unicode_width;

const MAX_INTEGER_SIGNIFICANT_DIGITS: usize = 34;
const MAX_FUNCTION_CALL_DEPTH: usize = 256;
const MAX_EXPRESSION_NESTING_DEPTH: usize = 256;
const TO_STRING_LIMIT: usize = 10_000;
type DisplaySegments<'a> =
    dyn Fn(&str) -> Result<Vec<(usize, usize, u8)>, unicode_width::ClusterWidthError> + 'a;

pub(crate) struct FunctionParameter {
    name: String,
    default: Option<DefaultExpression>,
    default_position: Option<(usize, usize)>,
}

struct FunctionDeclarationError {
    message: String,
    position: Option<(usize, usize)>,
}

impl From<String> for FunctionDeclarationError {
    fn from(message: String) -> Self {
        Self {
            message,
            position: None,
        }
    }
}

impl From<&str> for FunctionDeclarationError {
    fn from(message: &str) -> Self {
        Self {
            message: message.to_owned(),
            position: None,
        }
    }
}

fn trim_unicode_white_space(value: &str) -> String {
    value
        .trim_matches(|ch| {
            matches!(
                ch,
                '\u{0009}'..='\u{000D}'
                    | '\u{0020}'
                    | '\u{0085}'
                    | '\u{00A0}'
                    | '\u{1680}'
                    | '\u{2000}'..='\u{200A}'
                    | '\u{2028}'
                    | '\u{2029}'
                    | '\u{202F}'
                    | '\u{205F}'
                    | '\u{3000}'
            )
        })
        .to_owned()
}

fn to_string_runtime_value(value: &RuntimeValue) -> String {
    let text = value.display_text();
    let mut chars = text.chars();
    let mut text = chars.by_ref().take(TO_STRING_LIMIT).collect::<String>();
    if chars.next().is_some() {
        let mut truncated = text.chars().take(TO_STRING_LIMIT - 1).collect::<String>();
        truncated.push('…');
        text = truncated;
    }
    text
}

fn substring_index(value: RuntimeValue, start: bool) -> Result<usize, ValueError> {
    let RuntimeValue::Integer(value) = value else {
        return Err(if start {
            ValueError::SubstringStartRequiresInteger
        } else {
            ValueError::SubstringEndRequiresInteger
        });
    };
    if value == "-0" {
        return Ok(0);
    }
    if value.starts_with('-') {
        return Err(if start {
            ValueError::SubstringStartMustBeNonnegative
        } else {
            ValueError::SubstringEndMustBeNonnegative
        });
    }
    Ok(value.parse::<usize>().unwrap_or(usize::MAX))
}

fn slice_index(value: Option<RuntimeValue>, start: bool) -> Result<Option<usize>, ValueError> {
    let Some(value) = value else {
        return Ok(None);
    };
    let RuntimeValue::Integer(value) = value else {
        return Err(if start {
            ValueError::SliceStartRequiresInteger
        } else {
            ValueError::SliceEndRequiresInteger
        });
    };
    if value == "-0" {
        return Ok(Some(0));
    }
    if value.starts_with('-') {
        return Err(if start {
            ValueError::SliceStartMustBeNonnegative
        } else {
            ValueError::SliceEndMustBeNonnegative
        });
    }
    Ok(Some(value.parse::<usize>().unwrap_or(usize::MAX)))
}

fn slice_runtime_value(
    value: RuntimeValue,
    start: Option<RuntimeValue>,
    end: Option<RuntimeValue>,
) -> Result<RuntimeValue, ValueError> {
    let length = match &value {
        RuntimeValue::String(value) => value.chars().count(),
        RuntimeValue::List(values) => values.borrow().len(),
        _ => return Err(ValueError::SliceRequiresStringOrList),
    };
    let start = slice_index(start, true)?.unwrap_or(0).min(length);
    let end = slice_index(end, false)?.unwrap_or(length).min(length);
    let end = end.max(start);
    match value {
        RuntimeValue::String(value) => Ok(RuntimeValue::String(
            value.chars().skip(start).take(end - start).collect(),
        )),
        RuntimeValue::List(values) => {
            let values = values.borrow()[start..end].to_vec();
            Ok(RuntimeValue::List(Rc::new(RefCell::new(values))))
        }
        _ => unreachable!("slice value type was checked before slicing"),
    }
}

fn list_reference(
    value: RuntimeValue,
    error: ValueError,
) -> Result<Rc<RefCell<Vec<RuntimeValue>>>, ValueError> {
    match value {
        RuntimeValue::List(values) => Ok(values),
        _ => Err(error),
    }
}

fn list_index(value: RuntimeValue) -> Result<usize, ValueError> {
    let RuntimeValue::Integer(value) = value else {
        return Err(ValueError::IndexRequiresInteger);
    };
    value
        .parse::<usize>()
        .map_err(|_| ValueError::IndexOutOfRange)
}

fn read_indexed_value(
    value: RuntimeValue,
    index: RuntimeValue,
) -> Result<RuntimeValue, ValueError> {
    match value {
        RuntimeValue::List(list) => {
            let index = list_index(index)?;
            list.borrow()
                .get(index)
                .cloned()
                .ok_or(ValueError::IndexOutOfRange)
        }
        RuntimeValue::String(text) => {
            let RuntimeValue::Integer(index) = index else {
                return Err(ValueError::StringIndexRequiresInteger);
            };
            let index = index
                .parse::<usize>()
                .map_err(|_| ValueError::StringIndexOutOfRange)?;
            text.chars()
                .nth(index)
                .map(|character| RuntimeValue::String(character.to_string()))
                .ok_or(ValueError::StringIndexOutOfRange)
        }
        _ => Err(ValueError::IndexRequiresStringOrList),
    }
}

fn remove_list_index(
    list: Rc<RefCell<Vec<RuntimeValue>>>,
    index: RuntimeValue,
) -> Result<RuntimeValue, ValueError> {
    let index = list_index(index)?;
    let mut list = list.borrow_mut();
    if index >= list.len() {
        return Err(ValueError::IndexOutOfRange);
    }
    Ok(list.remove(index))
}

fn sort_list(value: RuntimeValue, descending: bool) -> Result<(), ValueError> {
    let name = if descending { "sortDescending" } else { "sort" };
    let list = list_reference(value, ValueError::SortRequiresList(name))?;
    let mut list = list.borrow_mut();
    let numbers_only = list
        .iter()
        .all(|value| matches!(value, RuntimeValue::Integer(_)));
    let strings_only = list
        .iter()
        .all(|value| matches!(value, RuntimeValue::String(_)));
    if !numbers_only && !strings_only {
        return Err(ValueError::SortRequiresSupportedValues(name));
    }
    if numbers_only {
        list.sort_by(|left, right| match (left, right) {
            (RuntimeValue::Integer(left), RuntimeValue::Integer(right)) => {
                let order = compare_signed_decimal(left, right);
                if descending { order.reverse() } else { order }
            }
            _ => unreachable!("sort input was validated as an integer list"),
        });
    } else {
        list.sort_by(|left, right| match (left, right) {
            (RuntimeValue::String(left), RuntimeValue::String(right)) => {
                let order = left.cmp(right);
                if descending { order.reverse() } else { order }
            }
            _ => unreachable!("sort input was validated as a string list"),
        });
    }
    Ok(())
}

fn clear_list(list: RuntimeValue) -> Result<(), ValueError> {
    let list = list_reference(list, ValueError::ClearRequiresList)?;
    list.borrow_mut().clear();
    Ok(())
}

fn find_list_index(
    list: Rc<RefCell<Vec<RuntimeValue>>>,
    target: RuntimeValue,
    last: bool,
) -> Option<usize> {
    let snapshot = list.borrow().clone();
    if last {
        snapshot.iter().rposition(|item| item == &target)
    } else {
        snapshot.iter().position(|item| item == &target)
    }
}

fn write_list_index(
    list: RuntimeValue,
    index: RuntimeValue,
    value: RuntimeValue,
) -> Result<(), ValueError> {
    let list = list_reference(list, ValueError::IndexAssignmentRequiresList)?;
    let index = list_index(index)?;
    let mut list = list.borrow_mut();
    let Some(slot) = list.get_mut(index) else {
        return Err(ValueError::IndexOutOfRange);
    };
    *slot = value;
    Ok(())
}

fn push_list_value(list: RuntimeValue, value: RuntimeValue) -> Result<(), ValueError> {
    let list = list_reference(list, ValueError::PushRequiresList)?;
    list.borrow_mut().push(value);
    Ok(())
}

fn unshift_list_value(list: RuntimeValue, value: RuntimeValue) -> Result<(), ValueError> {
    let list = list_reference(list, ValueError::UnshiftRequiresList)?;
    list.borrow_mut().insert(0, value);
    Ok(())
}

fn shift_list_value(list: RuntimeValue) -> Result<RuntimeValue, ValueError> {
    let list = list_reference(list, ValueError::ShiftRequiresList)?;
    let mut list = list.borrow_mut();
    if list.is_empty() {
        return Err(ValueError::ShiftRequiresNonEmptyList);
    }
    Ok(list.remove(0))
}

fn remove_list_value(
    list: Rc<RefCell<Vec<RuntimeValue>>>,
    target: RuntimeValue,
) -> Result<(), ValueError> {
    let index = list
        .borrow()
        .iter()
        .position(|item| item == &target)
        .ok_or(ValueError::RemoveValueNotFound)?;
    list.borrow_mut().remove(index);
    Ok(())
}

fn reverse_list(list: RuntimeValue) -> Result<(), ValueError> {
    let list = list_reference(list, ValueError::ReverseRequiresList)?;
    list.borrow_mut().reverse();
    Ok(())
}

fn list_insertion_index(
    list: &Rc<RefCell<Vec<RuntimeValue>>>,
    index: RuntimeValue,
) -> Result<usize, ValueError> {
    let index = list_index(index)?;
    if index > list.borrow().len() {
        return Err(ValueError::IndexOutOfRange);
    }
    Ok(index)
}

#[derive(Debug, PartialEq, Eq)]
enum Value {
    Integer(String),
    String(String),
    Variable(String),
    Shared(String),
    Boolean(bool),
}

#[derive(Clone, Debug)]
enum RuntimeValue {
    Void,
    Integer(String),
    String(String),
    Boolean(bool),
    List(Rc<RefCell<Vec<RuntimeValue>>>),
}

type ActiveForLoops = HashMap<usize, (String, RuntimeValue)>;
type ActiveEachLoops = HashMap<usize, (String, Vec<RuntimeValue>, usize)>;

fn is_supported_for_control_value(value: &RuntimeValue) -> bool {
    matches!(value, RuntimeValue::Integer(_) | RuntimeValue::Boolean(_))
}

fn for_control_values_have_same_type(first: &RuntimeValue, second: &RuntimeValue) -> bool {
    matches!(
        (first, second),
        (RuntimeValue::Integer(_), RuntimeValue::Integer(_))
            | (RuntimeValue::Boolean(_), RuntimeValue::Boolean(_))
    )
}

impl PartialEq for RuntimeValue {
    fn eq(&self, other: &Self) -> bool {
        fn values_equal(
            left: &RuntimeValue,
            right: &RuntimeValue,
            visited: &mut HashSet<(usize, usize)>,
        ) -> bool {
            match (left, right) {
                (RuntimeValue::Void, RuntimeValue::Void) => true,
                (RuntimeValue::Integer(left), RuntimeValue::Integer(right))
                | (RuntimeValue::String(left), RuntimeValue::String(right)) => left == right,
                (RuntimeValue::Boolean(left), RuntimeValue::Boolean(right)) => left == right,
                (RuntimeValue::List(left), RuntimeValue::List(right)) => {
                    if Rc::ptr_eq(left, right) {
                        return true;
                    }
                    let pair = (Rc::as_ptr(left) as usize, Rc::as_ptr(right) as usize);
                    if !visited.insert(pair) {
                        return true;
                    }
                    let left = left.borrow();
                    let right = right.borrow();
                    left.len() == right.len()
                        && left
                            .iter()
                            .zip(right.iter())
                            .all(|(left, right)| values_equal(left, right, visited))
                }
                _ => false,
            }
        }

        values_equal(self, other, &mut HashSet::new())
    }
}

impl Eq for RuntimeValue {}

impl RuntimeValue {
    fn display_text(&self) -> std::borrow::Cow<'_, str> {
        match self {
            Self::Void => std::borrow::Cow::Borrowed(""),
            Self::Integer(value) | Self::String(value) => std::borrow::Cow::Borrowed(value),
            Self::Boolean(value) => {
                if *value {
                    std::borrow::Cow::Borrowed("true")
                } else {
                    std::borrow::Cow::Borrowed("false")
                }
            }
            Self::List(_) => std::borrow::Cow::Owned(format_runtime_value(self)),
        }
    }
}

fn format_runtime_value(value: &RuntimeValue) -> String {
    fn append(value: &RuntimeValue, active: &mut HashSet<usize>, output: &mut String) {
        match value {
            RuntimeValue::Void => {}
            RuntimeValue::Integer(value) => output.push_str(value),
            RuntimeValue::Boolean(value) => output.push_str(if *value { "true" } else { "false" }),
            RuntimeValue::String(value) => output.push_str(value),
            RuntimeValue::List(values) => {
                let identity = Rc::as_ptr(values) as usize;
                if !active.insert(identity) {
                    output.push_str("<cycle>");
                    return;
                }
                output.push('[');
                for (index, item) in values.borrow().iter().enumerate() {
                    if index > 0 {
                        output.push_str(", ");
                    }
                    if let RuntimeValue::String(text) = item {
                        output.push('"');
                        for character in text.chars() {
                            match character {
                                '\\' => output.push_str("\\\\"),
                                '"' => output.push_str("\\\""),
                                '\n' => output.push_str("\\n"),
                                '\t' => output.push_str("\\t"),
                                _ => output.push(character),
                            }
                        }
                        output.push('"');
                    } else {
                        append(item, active, output);
                    }
                }
                output.push(']');
                active.remove(&identity);
            }
        }
    }

    let mut output = String::new();
    append(value, &mut HashSet::new(), &mut output);
    output
}

#[derive(Debug, PartialEq, Eq)]
enum Expression {
    Value(Value),
    FunctionCall(String, Vec<Expression>),
    Add(Vec<Expression>),
    List(Vec<Expression>),
    Index(Box<Expression>, Box<Expression>),
    Slice(
        Box<Expression>,
        Option<Box<Expression>>,
        Option<Box<Expression>>,
    ),
    SetIndex(Box<Expression>, Box<Expression>, Box<Expression>),
    Push(Box<Expression>, Box<Expression>),
    Unshift(Box<Expression>, Box<Expression>),
    RemoveValue(Box<Expression>, Box<Expression>),
    Insert(Box<Expression>, Box<Expression>, Box<Expression>),
    RemoveAt(Box<Expression>, Box<Expression>),
    Pop(Box<Expression>),
    Shift(Box<Expression>),
    Reverse(Box<Expression>),
    Clear(Box<Expression>),
    Find(Box<Expression>, Box<Expression>),
    FindLast(Box<Expression>, Box<Expression>),
    Contains(Box<Expression>, Box<Expression>),
    Sort(Box<Expression>),
    SortDescending(Box<Expression>),
    CopyList(Box<Expression>),
    Length(Box<Expression>),
    Split(Box<Expression>, Box<Expression>),
    Join(Box<Expression>, Box<Expression>),
    ToUpper(Box<Expression>),
    ToLower(Box<Expression>),
    Trim(Box<Expression>),
    ToString(Box<Expression>),
    NormalizeNfc(Box<Expression>),
    ToNumber(Box<Expression>),
    CanConvertToNumber(Box<Expression>),
    Replace(Box<Expression>, Box<Expression>, Box<Expression>),
    Substring(Box<Expression>, Box<Expression>, Box<Expression>),
    TextPredicate(TextPredicate, Box<Expression>, Box<Expression>),
    TextSearch(TextSearch, Box<Expression>, Box<Expression>),
}

#[derive(Debug, PartialEq, Eq)]
enum TextPredicate {
    Contains,
    StartsWith,
    EndsWith,
}

#[derive(Debug, PartialEq, Eq)]
enum TextSearch {
    First,
    Last,
}

impl TextSearch {
    fn name(&self) -> &'static str {
        match self {
            Self::First => "findText",
            Self::Last => "findTextLast",
        }
    }
}

impl TextPredicate {
    fn name(&self) -> &'static str {
        match self {
            Self::Contains => "containsText",
            Self::StartsWith => "startsWith",
            Self::EndsWith => "endsWith",
        }
    }
}

fn is_boolean_builtin_expression(expression: &Expression) -> bool {
    matches!(
        expression,
        Expression::CanConvertToNumber(_)
            | Expression::Contains(..)
            | Expression::TextPredicate(..)
    )
}

enum DefaultValue {
    Integer(String),
    String(String),
    Boolean(bool),
    Parameter(String),
    Shared(String),
}

enum DefaultExpression {
    Value(DefaultValue),
    Add(Vec<DefaultExpression>),
    Builtin(Expression),
    FunctionCall(Expression),
}

#[derive(Debug, PartialEq, Eq)]
enum Instruction {
    Else,
    Break,
    Continue,
    Assign(String, Expression, bool, bool),
    Evaluate(Expression),
    AssignCondition(String, Condition, bool, bool),
    Eat(String, bool),
    Call(String, Vec<Expression>),
    CallAssign(String, String, Vec<Expression>, bool, bool),
    ChirpCall(String, Vec<Expression>),
    ChirpText(String),
    ChirpValue(Expression),
    ChirpCondition(Condition),
}

#[derive(Debug, PartialEq, Eq)]
enum Condition {
    Literal(bool),
    BooleanVariable(String),
    FunctionCall(String, Vec<Expression>),
    ValuePredicate(Expression),
    Compare(Vec<Expression>, Vec<Comparison>),
    CompareWithCalls(Vec<ComparisonOperand>, Vec<Comparison>),
    And(Vec<Condition>),
    Or(Vec<Condition>),
    Not(Box<Condition>),
}

#[derive(Debug, PartialEq, Eq)]
enum ComparisonOperand {
    Expression(Expression),
    FunctionCall(String, Vec<Expression>),
}

#[derive(Debug, PartialEq, Eq)]
enum Comparison {
    Less,
    LessEqual,
    Greater,
    GreaterEqual,
    Equal,
    NotEqual,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum ExitLabel {
    True,
    False,
    Input,
    Done,
}

impl ExitLabel {
    fn exit_index(self) -> usize {
        match self {
            Self::True | Self::Input => 0,
            Self::False | Self::Done => 1,
        }
    }
}

#[derive(Debug)]
enum CompileError {
    Source(String),
    Map(map::MapError),
}

#[derive(Debug)]
enum ConditionError {
    Syntax,
    IntegerTooLarge,
}

fn strip_condition_group(input: &str) -> Option<&str> {
    if !input.starts_with('(') {
        return None;
    }
    let mut depth = 0usize;
    let mut in_string = false;
    let mut escaped = false;
    for (index, ch) in input.char_indices() {
        if in_string {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                in_string = false;
            }
            continue;
        }
        if ch == '"' {
            in_string = true;
            continue;
        }
        match ch {
            '(' => depth += 1,
            ')' => {
                depth = depth.checked_sub(1)?;
                if depth == 0 {
                    return (index + ch.len_utf8() == input.len()).then_some(&input[1..index]);
                }
            }
            _ => {}
        }
    }

    None
}

fn split_condition<'a>(input: &'a str, operator: &str) -> Result<Vec<&'a str>, ConditionError> {
    let mut parts = Vec::new();
    let mut depth = 0usize;
    let mut start = 0usize;
    let mut index = 0usize;
    let mut in_string = false;
    let mut escaped = false;
    while index < input.len() {
        if !in_string && depth == 0 && input[index..].starts_with(operator) {
            if input[start..index].trim_matches(' ').is_empty() {
                return Err(ConditionError::Syntax);
            }
            parts.push(&input[start..index]);
            index += operator.len();
            start = index;
            continue;
        }
        let ch = input[index..]
            .chars()
            .next()
            .ok_or(ConditionError::Syntax)?;
        if in_string {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                in_string = false;
            }
            index += ch.len_utf8();
            continue;
        }
        if ch == '"' {
            in_string = true;
            index += ch.len_utf8();
            continue;
        }
        match ch {
            '(' => depth += 1,
            ')' => {
                depth = depth.checked_sub(1).ok_or(ConditionError::Syntax)?;
            }
            _ => {}
        }
        index += ch.len_utf8();
    }
    if depth != 0 || in_string || input[start..].trim_matches(' ').is_empty() {
        return Err(ConditionError::Syntax);
    }
    parts.push(&input[start..]);
    Ok(parts)
}

fn parse_condition_groups(
    groups: Vec<&str>,
    experimental_functions: bool,
) -> Result<Vec<Condition>, ConditionError> {
    groups
        .into_iter()
        .map(|group| {
            let group = group.trim_matches(' ');
            let inner = strip_condition_group(group).ok_or(ConditionError::Syntax)?;
            parse_condition(inner, experimental_functions)
        })
        .collect()
}

fn parse_disjunction_groups(groups: Vec<&str>) -> Result<Vec<Condition>, ConditionError> {
    groups
        .into_iter()
        .map(|group| {
            let group = group.trim_matches(' ');
            if strip_condition_group(group).is_none() && split_condition(group, "&&")?.len() == 1 {
                return Err(ConditionError::Syntax);
            }
            parse_condition(group, true)
        })
        .collect()
}

fn parse_condition(input: &str, experimental_functions: bool) -> Result<Condition, ConditionError> {
    let input = input.trim_matches(' ');
    if experimental_functions {
        if let Some(inner) = strip_condition_group(input) {
            return parse_condition(inner, true);
        }
        let disjunction = split_condition(input, "||")?;
        if disjunction.len() > 1 {
            return Ok(Condition::Or(parse_disjunction_groups(disjunction)?));
        }
        let conjunction = split_condition(input, "&&")?;
        if conjunction.len() > 1 {
            return Ok(Condition::And(parse_condition_groups(conjunction, true)?));
        }
        if let Some(operand) = input.strip_prefix('!') {
            let operand = operand.trim_matches(' ');
            if matches!(operand, "true" | "false") {
                return Ok(Condition::Not(Box::new(parse_condition(operand, true)?)));
            }
            let inner = strip_condition_group(operand)
                .or_else(|| parse_function_call(operand).ok().flatten().map(|_| operand))
                .or_else(|| {
                    parse_function_argument_builtin_call(operand)
                        .ok()
                        .flatten()
                        .filter(is_boolean_builtin_expression)
                        .map(|_| operand)
                })
                .ok_or(ConditionError::Syntax)?;
            return Ok(Condition::Not(Box::new(parse_condition(inner, true)?)));
        }
    }
    match input {
        "true" => return Ok(Condition::Literal(true)),
        "false" => return Ok(Condition::Literal(false)),
        _ => {}
    }
    let (operands, operators) = match split_comparison_chain(input) {
        Ok(parts) => parts,
        Err(ConditionError::Syntax) if experimental_functions && is_identifier(input) => {
            return Ok(Condition::BooleanVariable(input.to_owned()));
        }
        Err(ConditionError::Syntax) if experimental_functions => {
            if let Some(expression) =
                parse_function_argument_builtin_call(input).map_err(|_| ConditionError::Syntax)?
            {
                if is_boolean_builtin_expression(&expression) {
                    return Ok(Condition::ValuePredicate(expression));
                }
            }
            if let Some((name, arguments)) =
                parse_function_call(input).map_err(|_| ConditionError::Syntax)?
            {
                return Ok(Condition::FunctionCall(name, arguments));
            }
            return Err(ConditionError::Syntax);
        }
        Err(error) => return Err(error),
    };
    if operators.len() > 1 && !experimental_functions {
        return Err(ConditionError::Syntax);
    }
    let parsed_operands: Vec<_> = operands
        .into_iter()
        .map(|operand| parse_comparison_operand(operand, experimental_functions))
        .collect();
    if parsed_operands
        .iter()
        .any(|operand| matches!(operand, Err(ConditionError::Syntax)))
    {
        return Err(ConditionError::Syntax);
    }
    let parsed_operands = parsed_operands.into_iter().collect::<Result<Vec<_>, _>>()?;
    let has_function_call = parsed_operands.iter().any(|operand| match operand {
        ComparisonOperand::Expression(expression) => expression_contains_function_call(expression),
        ComparisonOperand::FunctionCall(_, _) => true,
    });
    if has_function_call {
        return Ok(Condition::CompareWithCalls(parsed_operands, operators));
    }
    let operands = parsed_operands
        .into_iter()
        .map(|operand| match operand {
            ComparisonOperand::Expression(expression) => Ok(expression),
            ComparisonOperand::FunctionCall(_, _) => unreachable!(),
        })
        .collect::<Result<Vec<_>, ConditionError>>()?;
    Ok(Condition::Compare(operands, operators))
}

fn split_comparison_chain(input: &str) -> Result<(Vec<&str>, Vec<Comparison>), ConditionError> {
    let mut operands = Vec::new();
    let mut operators = Vec::new();
    let mut start = 0;
    let mut depth = 0usize;
    let mut skip_until = 0;
    let mut in_string = false;
    let mut escaped = false;
    for (index, ch) in input.char_indices() {
        if index < skip_until {
            continue;
        }
        if in_string {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                in_string = false;
            }
            continue;
        }
        if ch == '"' {
            in_string = true;
            continue;
        }
        match ch {
            '(' => {
                depth += 1;
                if depth > MAX_EXPRESSION_NESTING_DEPTH {
                    return Err(ConditionError::Syntax);
                }
            }
            ')' => {
                depth = depth.checked_sub(1).ok_or(ConditionError::Syntax)?;
            }
            _ if depth == 0 => {
                let tail = &input[index..];
                let (operator, length) = if tail.starts_with("<=") {
                    (Some(Comparison::LessEqual), 2)
                } else if tail.starts_with(">=") {
                    (Some(Comparison::GreaterEqual), 2)
                } else if tail.starts_with("==") {
                    (Some(Comparison::Equal), 2)
                } else if tail.starts_with("!=") {
                    (Some(Comparison::NotEqual), 2)
                } else if tail.starts_with('<') {
                    (Some(Comparison::Less), 1)
                } else if tail.starts_with('>') {
                    (Some(Comparison::Greater), 1)
                } else if tail.starts_with('=') {
                    return Err(ConditionError::Syntax);
                } else {
                    (None, 0)
                };
                if let Some(operator) = operator {
                    operands.push(input[start..index].trim_matches(' '));
                    operators.push(operator);
                    start = index + length;
                    skip_until = start;
                }
            }
            _ => {}
        }
    }
    if depth != 0 || in_string || operators.is_empty() {
        return Err(ConditionError::Syntax);
    }
    operands.push(input[start..].trim_matches(' '));
    Ok((operands, operators))
}

fn parse_condition_expression(
    input: &str,
    experimental_functions: bool,
) -> Result<Expression, ConditionError> {
    let parsed = if experimental_functions {
        parse_experimental_expression(input)
    } else {
        parse_value(input).map(Expression::Value)
    };
    parsed.map_err(|error| {
        if error == "integer literal exceeds 34 significant digits" {
            ConditionError::IntegerTooLarge
        } else {
            ConditionError::Syntax
        }
    })
}

fn parse_comparison_operand(
    input: &str,
    experimental_functions: bool,
) -> Result<ComparisonOperand, ConditionError> {
    if experimental_functions {
        let mut candidate = input.trim_matches(' ');
        while let Some(inner) = strip_condition_group(candidate) {
            candidate = inner.trim_matches(' ');
        }
        match parse_function_call(candidate) {
            Ok(Some((name, arguments))) => {
                return Ok(ComparisonOperand::FunctionCall(name, arguments));
            }
            Ok(None) | Err(_) => {}
        }
        match parse_function_argument_expression(candidate) {
            Ok(expression) if expression_contains_function_call(&expression) => {
                return Ok(ComparisonOperand::Expression(expression));
            }
            Ok(_) | Err(_) => {}
        }
    }
    parse_condition_expression(input, experimental_functions).map(ComparisonOperand::Expression)
}

#[cfg(test)]
fn compile_with_warnings(
    source: &str,
    warnings: &mut Vec<map::Warning>,
) -> Result<map::Program, CompileError> {
    compile_with_display_width(source, warnings, None)
}

fn normalize_source_text(source: &str) -> String {
    let source = source.strip_prefix('\u{feff}').unwrap_or(source);
    source.replace("\r\n", "\n")
}

#[cfg(test)]
fn compile_with_display_width(
    source: &str,
    warnings: &mut Vec<map::Warning>,
    display_segments: Option<&DisplaySegments<'_>>,
) -> Result<map::Program, CompileError> {
    compile_with_options(source, warnings, display_segments, false)
}

fn compile_with_options(
    source: &str,
    warnings: &mut Vec<map::Warning>,
    display_segments: Option<&DisplaySegments<'_>>,
    experimental_functions: bool,
) -> Result<map::Program, CompileError> {
    let source = normalize_source_text(source);
    let source = source.as_str();
    for ch in source.chars() {
        if ch.is_control() && ch != '\n' {
            return Err(CompileError::Source(format!(
                "unsupported control character U+{:04X}",
                ch as u32
            )));
        }
        if matches!(ch, '\u{2028}' | '\u{2029}' | '\u{feff}') {
            return Err(CompileError::Source(format!(
                "prohibited character U+{:04X}",
                ch as u32
            )));
        }
    }

    for (row, line) in source.split('\n').enumerate() {
        let trimmed = line.trim_start_matches(' ');
        let keyword = trimmed.split(' ').next().unwrap_or("");
        if matches!(keyword, "weave" | "publish")
            || (keyword == "function" && !experimental_functions)
        {
            return Err(CompileError::Map(map::MapError::Connections(vec![
                map::Diagnostic {
                    row: row + 1,
                    column: line.len() - trimmed.len() + 1,
                    message: format!("{keyword} declarations are not supported by this CLI"),
                    hint: if keyword == "function" {
                        "User-defined functions require --experimental-functions.".into()
                    } else {
                        "Modules and user-defined functions are not implemented; use a single execution map."
                            .into()
                    },
                },
            ])));
        }
    }
    let mut lines = source.split('\n');
    let header = lines
        .next()
        .expect("split always returns at least one line");
    let invalid_header =
        || CompileError::Source("line 1: expected [☕ = integer] declaration".into());
    let amount = header
        .strip_prefix("[☕")
        .and_then(|s| s.trim_start_matches(' ').strip_prefix('='))
        .and_then(|s| s.strip_suffix(']'))
        .map(|s| s.trim_matches(' '))
        .ok_or_else(invalid_header)?;
    if amount.is_empty() || !amount.bytes().all(|c| c.is_ascii_digit()) {
        return Err(invalid_header());
    }
    let significant = amount.trim_start_matches('0');
    if significant.len() > 5 {
        return Err(CompileError::Source(
            "line 1: caffeine must be between 0 and 10000".into(),
        ));
    }
    let caffeine = if significant.is_empty() {
        0
    } else {
        significant
            .parse::<u32>()
            .expect("at most five ASCII digits fit in u32")
    };
    if caffeine > 10_000 {
        return Err(CompileError::Source(
            "line 1: caffeine must be between 0 and 10000".into(),
        ));
    }
    let source_lines: Vec<_> = lines.collect();
    let mut map_lines = Vec::new();
    let mut function_sources: Vec<(String, Vec<FunctionParameter>, bool, Vec<&str>, usize)> =
        Vec::new();
    let mut current_function: Option<(String, Vec<FunctionParameter>, bool, Vec<&str>, usize)> =
        None;
    let mut main_started = false;
    let mut main_content_started = false;
    for (index, line) in source_lines.iter().enumerate() {
        let trimmed = line.trim_start_matches(' ');
        if trimmed == "function" || trimmed.starts_with("function ") {
            if !experimental_functions {
                unreachable!("function declarations were rejected above");
            }
            if main_content_started {
                return Err(CompileError::Map(map::MapError::Connections(vec![
                    map::Diagnostic {
                        row: index + 2,
                        column: 1,
                        message: "function definitions must precede the main execution map".into(),
                        hint: std::borrow::Cow::Borrowed(""),
                    },
                ])));
            }
            if let Some(function) = current_function.take() {
                function_sources.push(function);
            }
            let (name, parameters, returns) =
                parse_function_declaration(line, index + 2).map_err(|error| {
                    match error.position {
                        Some((row, column)) => {
                            CompileError::Map(map::MapError::Connections(vec![map::Diagnostic {
                                row,
                                column,
                                message: error.message,
                                hint: std::borrow::Cow::Borrowed(""),
                            }]))
                        }
                        None => {
                            CompileError::Source(format!("line {}: {}", index + 2, error.message))
                        }
                    }
                })?;
            if function_sources.iter().any(|function| function.0 == name)
                || current_function
                    .as_ref()
                    .is_some_and(|function| function.0 == name)
            {
                return Err(CompileError::Source(format!(
                    "line {}: duplicate function definition: {name}",
                    index + 2
                )));
            }
            current_function = Some((name, parameters, returns, Vec::new(), index + 1));
            map_lines.push("");
            continue;
        }
        if !main_started && trimmed.starts_with("[start]") {
            if let Some(function) = current_function.take() {
                function_sources.push(function);
            }
            main_started = true;
            main_content_started = true;
            map_lines.push(*line);
            continue;
        }
        if let Some(function) = current_function.as_mut() {
            function.3.push(*line);
            map_lines.push("");
        } else {
            if !trimmed.is_empty() && !trimmed.starts_with("//") {
                main_content_started = true;
            }
            map_lines.push(*line);
        }
    }
    if let Some(function) = current_function {
        function_sources.push(function);
    }
    if map_lines.iter().all(|line| {
        line.trim_matches(' ').is_empty() || line.trim_start_matches(' ').starts_with("//")
    }) {
        return Err(CompileError::Source("missing execution map".into()));
    }
    let mut program = if experimental_functions {
        map::compile_map_with_experimental_functions(&map_lines, warnings, display_segments)
    } else {
        map::compile_map_with_display_width(&map_lines, warnings, display_segments)
    }
    .map_err(CompileError::Map)?;
    program.caffeine = caffeine;
    program.source_lines = std::iter::once(header)
        .chain(source_lines.iter().copied())
        .map(str::to_owned)
        .collect();
    for (name, parameters, returns, body, row_offset) in function_sources {
        if body.iter().all(|line| {
            line.trim_matches(' ').is_empty() || line.trim_start_matches(' ').starts_with("//")
        }) {
            return Err(CompileError::Map(map::MapError::Connections(vec![
                map::Diagnostic {
                    row: row_offset + 1,
                    column: 1,
                    message: format!("missing execution map for function {name}"),
                    hint: std::borrow::Cow::Borrowed(""),
                },
            ])));
        }
        let warning_start = warnings.len();
        let mut function_program = map::compile_function_map(&body, warnings, display_segments)
            .map_err(|error| CompileError::Map(offset_map_error(error, row_offset)))?;
        for warning in &mut warnings[warning_start..] {
            warning.row += row_offset;
        }
        for node in &mut function_program.nodes {
            node.row += row_offset as isize;
        }
        for node in &function_program.nodes {
            let invalid_return = match (&node.kind, returns) {
                (map::BoxKind::End, true)
                | (map::BoxKind::Return(map::ReturnValue::Void), true) => {
                    Some(format!("function {name} requires a value on every return"))
                }
                (
                    map::BoxKind::Return(
                        map::ReturnValue::Expression(_)
                        | map::ReturnValue::Condition(_)
                        | map::ReturnValue::FunctionCall(_, _),
                    ),
                    false,
                ) => Some(format!("function {name} requires a return without a value")),
                _ => None,
            };
            if let Some(message) = invalid_return {
                return Err(CompileError::Map(map::MapError::Connections(vec![
                    map::Diagnostic {
                        row: node.row as usize + 2,
                        column: node.left as usize + 1,
                        message,
                        hint: std::borrow::Cow::Borrowed(""),
                    },
                ])));
            }
        }
        function_program.caffeine = caffeine;
        function_program.source_lines = program.source_lines.clone();
        program.function_order.push(name.clone());
        program.functions.insert(
            name,
            map::Function {
                parameters,
                returns,
                program: Box::new(function_program),
            },
        );
    }
    validate_function_calls(&program)?;
    collect_variable_scopes(&mut program)?;
    Ok(program)
}

fn parse_function_declaration(
    line: &str,
    row: usize,
) -> Result<(String, Vec<FunctionParameter>, bool), FunctionDeclarationError> {
    let declaration = line.trim_matches(' ');
    let declaration = declaration
        .strip_prefix("function ")
        .ok_or("expected function name(parameters) with optional returns".to_owned())?;
    let open = declaration
        .find('(')
        .ok_or("expected function name(parameters) with optional returns".to_owned())?;
    let close = declaration
        .rfind(')')
        .ok_or("expected function name(parameters) with optional returns".to_owned())?;
    let name_source = &declaration[..open];
    let name = name_source.trim_matches(' ');
    let suffix_source = &declaration[close + 1..];
    let suffix = suffix_source.trim_matches(' ');
    if name_source.trim_end_matches(' ') != name_source
        || (suffix == "returns" && !suffix_source.starts_with(' '))
    {
        return Err(FunctionDeclarationError {
            message: "expected function name(parameters) with optional returns".into(),
            position: Some((row, 1)),
        });
    }
    if !is_identifier(name) || !matches!(suffix, "" | "returns") || close < open {
        return Err("expected function name(parameters) with optional returns".into());
    }
    if is_reserved_function_name(name) {
        return Err("invalid or reserved function name".into());
    }
    let arguments = &declaration[open + 1..close];
    let arguments_offset =
        line.len() - line.trim_start_matches(' ').len() + "function ".len() + open + 1;
    let mut argument_offset = 0;
    let mut parameters = Vec::new();
    let mut saw_default = false;
    if !arguments.trim_matches(' ').is_empty() {
        let declarations =
            split_expression_terms(arguments, ',')?.unwrap_or_else(|| vec![arguments]);
        if declarations
            .iter()
            .any(|declaration| declaration.trim_matches(' ').is_empty())
        {
            return Err(FunctionDeclarationError {
                message: "invalid or reserved function or parameter name; expected a supported default expression".into(),
                position: Some((row, 1)),
            });
        }
        for declaration in declarations {
            let (parameter, default, default_position) = match declaration.split_once('=') {
                Some((parameter, default)) => {
                    saw_default = true;
                    let leading_spaces = default.len() - default.trim_start_matches(' ').len();
                    let column = line[..arguments_offset
                        + argument_offset
                        + parameter.len()
                        + 1
                        + leading_spaces]
                        .chars()
                        .count()
                        + 1;
                    let default =
                        parse_default_expression(default.trim_matches(' ')).map_err(|error| {
                            if error
                                .split_once(" expects exactly ")
                                .map_or(false, |(name, _)| is_value_builtin_name(name))
                            {
                                error
                            } else {
                                "function defaults must be supported expressions".to_owned()
                            }
                        })?;
                    (
                        parameter.trim_matches(' '),
                        Some(default),
                        Some((row, column)),
                    )
                }
                None => {
                    if saw_default {
                        return Err(FunctionDeclarationError {
                            message: "default parameters must follow required parameters".into(),
                            position: Some((row, 1)),
                        });
                    }
                    (declaration.trim_matches(' '), None, None)
                }
            };
            if !is_identifier(parameter) {
                return Err("numeric functions require named parameters".into());
            }
            if is_reserved_function_name(parameter) {
                return Err("invalid or reserved function or parameter name".into());
            }
            if parameters
                .iter()
                .any(|existing: &FunctionParameter| existing.name == parameter)
            {
                return Err(FunctionDeclarationError {
                    message: "duplicate function parameter".into(),
                    position: Some((row, 1)),
                });
            }
            parameters.push(FunctionParameter {
                name: parameter.to_owned(),
                default,
                default_position,
            });
            argument_offset += declaration.len() + 1;
        }
    }
    for (index, parameter) in parameters.iter().enumerate() {
        let Some(default) = &parameter.default else {
            continue;
        };
        for (reference_index, referenced_parameter) in parameters.iter().enumerate() {
            if default_expression_references(default, &referenced_parameter.name) {
                if reference_index >= index {
                    return Err(FunctionDeclarationError {
                        message: format!(
                            "default value of parameter {} cannot reference current or later parameter: {}",
                            parameter.name, referenced_parameter.name
                        ),
                        position: parameter.default_position,
                    });
                }
            }
        }
    }
    Ok((name.to_owned(), parameters, suffix == "returns"))
}

fn parse_default_value(input: &str) -> Result<DefaultValue, String> {
    let input = input.trim_matches(' ');
    match parse_experimental_value(input)? {
        Value::Integer(value) => Ok(DefaultValue::Integer(value)),
        Value::String(value) => Ok(DefaultValue::String(value)),
        Value::Variable(name) => Ok(DefaultValue::Parameter(name)),
        Value::Shared(name) => Ok(DefaultValue::Shared(name)),
        Value::Boolean(value) => Ok(DefaultValue::Boolean(value)),
    }
}

fn parse_default_expression(input: &str) -> Result<DefaultExpression, String> {
    parse_default_expression_at(input, 0)
}

fn parse_default_expression_at(input: &str, depth: usize) -> Result<DefaultExpression, String> {
    let input = input.trim_matches(' ');
    if input.is_empty() {
        return Err("expected a supported default expression".into());
    }
    if depth > MAX_EXPRESSION_NESTING_DEPTH {
        return Err("default expression nesting exceeds 256".into());
    }
    if let Some(inner) = strip_outer_parentheses(input)? {
        return parse_default_expression_at(inner, depth + 1);
    }
    let parsed = parse_function_argument_expression(input)?;
    let mut calls = Vec::new();
    collect_expression_function_calls(&parsed, &mut calls);
    if !calls.is_empty() {
        return Ok(DefaultExpression::FunctionCall(parsed));
    }

    if let Some(terms) = split_expression_terms(input, '+')? {
        let expressions = terms
            .into_iter()
            .map(|term| parse_default_expression_at(term, depth + 1))
            .collect::<Result<Vec<_>, _>>()?;
        return Ok(DefaultExpression::Add(expressions));
    }
    if let Some(expression) = parse_value_builtin_call(input)? {
        return Ok(DefaultExpression::Builtin(expression));
    }
    if matches!(
        &parsed,
        Expression::List(_) | Expression::Index(_, _) | Expression::Slice(_, _, _)
    ) {
        return Ok(DefaultExpression::Builtin(parsed));
    }
    Ok(DefaultExpression::Value(parse_default_value(input)?))
}

fn split_expression_terms(input: &str, operator: char) -> Result<Option<Vec<&str>>, String> {
    let mut terms = Vec::new();
    let mut start = 0;
    let mut parentheses = 0;
    let mut brackets = 0;
    let mut in_string = false;
    let mut escaped = false;
    for (index, ch) in input.char_indices() {
        if in_string {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                in_string = false;
            }
            continue;
        }
        if ch == '"' {
            in_string = true;
            continue;
        }
        match ch {
            '(' => {
                parentheses += 1;
                if parentheses > MAX_EXPRESSION_NESTING_DEPTH {
                    return Err("expression nesting exceeds 256".into());
                }
            }
            ')' => {
                if parentheses == 0 {
                    return Err("unmatched closing parenthesis in expression".into());
                }
                parentheses -= 1;
            }
            '[' => brackets += 1,
            ']' => {
                if brackets == 0 {
                    return Err("unmatched closing bracket in expression".into());
                }
                brackets -= 1;
            }
            ch if ch == operator && parentheses == 0 && brackets == 0 => {
                terms.push(&input[start..index]);
                start = index + ch.len_utf8();
            }
            _ => {}
        }
    }
    if parentheses != 0 {
        return Err("unclosed parenthesis in expression".into());
    }
    if brackets != 0 {
        return Err("unclosed bracket in expression".into());
    }
    if in_string {
        return Err("unterminated string".into());
    }
    if terms.is_empty() {
        Ok(None)
    } else {
        terms.push(&input[start..]);
        Ok(Some(terms))
    }
}

fn strip_outer_parentheses(input: &str) -> Result<Option<&str>, String> {
    if !input.starts_with('(') {
        return Ok(None);
    }
    let mut depth = 0;
    let mut in_string = false;
    let mut escaped = false;
    for (index, ch) in input.char_indices() {
        if in_string {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                in_string = false;
            }
            continue;
        }
        if ch == '"' {
            in_string = true;
            continue;
        }
        match ch {
            '(' => {
                depth += 1;
                if depth > MAX_EXPRESSION_NESTING_DEPTH {
                    return Err("expression nesting exceeds 256".into());
                }
            }
            ')' => {
                if depth == 0 {
                    return Err("unmatched closing parenthesis in expression".into());
                }
                depth -= 1;
                if depth == 0 {
                    return Ok((index + ch.len_utf8() == input.len()).then_some(&input[1..index]));
                }
            }
            _ => {}
        }
    }
    Err("unclosed parenthesis in expression".into())
}

fn expression_references_parameter(expression: &Expression, name: &str) -> bool {
    match expression {
        Expression::Value(Value::Variable(parameter)) => parameter == name,
        Expression::Value(_) => false,
        Expression::FunctionCall(_, expressions)
        | Expression::Add(expressions)
        | Expression::List(expressions) => expressions
            .iter()
            .any(|expression| expression_references_parameter(expression, name)),
        Expression::Length(value)
        | Expression::Trim(value)
        | Expression::ToString(value)
        | Expression::ToUpper(value)
        | Expression::ToLower(value)
        | Expression::NormalizeNfc(value)
        | Expression::ToNumber(value)
        | Expression::CanConvertToNumber(value)
        | Expression::Sort(value)
        | Expression::SortDescending(value)
        | Expression::CopyList(value)
        | Expression::Pop(value)
        | Expression::Shift(value)
        | Expression::Reverse(value)
        | Expression::Clear(value) => expression_references_parameter(value, name),
        Expression::Split(first, second)
        | Expression::Join(first, second)
        | Expression::Index(first, second)
        | Expression::Push(first, second)
        | Expression::Unshift(first, second)
        | Expression::RemoveValue(first, second)
        | Expression::RemoveAt(first, second)
        | Expression::Find(first, second)
        | Expression::FindLast(first, second)
        | Expression::Contains(first, second) => {
            expression_references_parameter(first, name)
                || expression_references_parameter(second, name)
        }
        Expression::Slice(value, start, end) => {
            expression_references_parameter(value, name)
                || start
                    .as_deref()
                    .is_some_and(|start| expression_references_parameter(start, name))
                || end
                    .as_deref()
                    .is_some_and(|end| expression_references_parameter(end, name))
        }
        Expression::Replace(first, second, third)
        | Expression::Substring(first, second, third)
        | Expression::SetIndex(first, second, third)
        | Expression::Insert(first, second, third) => {
            expression_references_parameter(first, name)
                || expression_references_parameter(second, name)
                || expression_references_parameter(third, name)
        }
        Expression::TextPredicate(_, first, second) | Expression::TextSearch(_, first, second) => {
            expression_references_parameter(first, name)
                || expression_references_parameter(second, name)
        }
    }
}

fn default_expression_references(expression: &DefaultExpression, name: &str) -> bool {
    match expression {
        DefaultExpression::Value(DefaultValue::Parameter(parameter)) => parameter == name,
        DefaultExpression::Value(_) => false,
        DefaultExpression::Builtin(expression) => expression_references_parameter(expression, name),
        DefaultExpression::FunctionCall(expression) => {
            expression_references_parameter(expression, name)
        }
        DefaultExpression::Add(expressions) => expressions
            .iter()
            .any(|expression| default_expression_references(expression, name)),
    }
}

fn offset_map_error(error: map::MapError, offset: usize) -> map::MapError {
    match error {
        map::MapError::Connections(mut diagnostics) => {
            for diagnostic in &mut diagnostics {
                diagnostic.row += offset;
            }
            map::MapError::Connections(diagnostics)
        }
        map::MapError::Diagnostics {
            mut positions,
            message,
        } => {
            for (row, _) in &mut positions {
                *row += offset;
            }
            map::MapError::Diagnostics { positions, message }
        }
        error => error,
    }
}

fn collect_condition_function_calls<'a>(
    condition: &'a Condition,
    calls: &mut Vec<(&'a str, &'a [Expression], bool)>,
) {
    match condition {
        Condition::FunctionCall(name, arguments) => calls.push((name, arguments, true)),
        Condition::CompareWithCalls(operands, _) => {
            for operand in operands {
                match operand {
                    ComparisonOperand::FunctionCall(name, arguments) => {
                        calls.push((name, arguments, true));
                    }
                    ComparisonOperand::Expression(expression) => {
                        collect_expression_function_calls(expression, calls);
                    }
                }
            }
        }
        Condition::And(conditions) | Condition::Or(conditions) => {
            for condition in conditions {
                collect_condition_function_calls(condition, calls);
            }
        }
        Condition::Not(condition) => collect_condition_function_calls(condition, calls),
        Condition::ValuePredicate(expression) => {
            collect_expression_function_calls(expression, calls);
        }
        Condition::Literal(_) | Condition::BooleanVariable(_) | Condition::Compare(_, _) => {}
    }
}

fn collect_expression_function_calls<'a>(
    expression: &'a Expression,
    calls: &mut Vec<(&'a str, &'a [Expression], bool)>,
) {
    match expression {
        Expression::FunctionCall(name, arguments) => {
            calls.push((name, arguments, true));
            for argument in arguments {
                collect_expression_function_calls(argument, calls);
            }
        }
        Expression::Add(expressions) | Expression::List(expressions) => {
            for expression in expressions {
                collect_expression_function_calls(expression, calls);
            }
        }
        Expression::Length(value)
        | Expression::Trim(value)
        | Expression::ToString(value)
        | Expression::ToUpper(value)
        | Expression::ToLower(value)
        | Expression::NormalizeNfc(value)
        | Expression::ToNumber(value)
        | Expression::CanConvertToNumber(value)
        | Expression::Sort(value)
        | Expression::SortDescending(value)
        | Expression::CopyList(value)
        | Expression::Pop(value)
        | Expression::Shift(value)
        | Expression::Reverse(value)
        | Expression::Clear(value) => {
            collect_expression_function_calls(value, calls);
        }
        Expression::Split(first, second)
        | Expression::Join(first, second)
        | Expression::Index(first, second)
        | Expression::Push(first, second)
        | Expression::Unshift(first, second)
        | Expression::RemoveValue(first, second)
        | Expression::RemoveAt(first, second)
        | Expression::Find(first, second)
        | Expression::FindLast(first, second)
        | Expression::Contains(first, second) => {
            collect_expression_function_calls(first, calls);
            collect_expression_function_calls(second, calls);
        }
        Expression::Slice(value, start, end) => {
            for expression in [Some(value.as_ref()), start.as_deref(), end.as_deref()]
                .into_iter()
                .flatten()
            {
                collect_expression_function_calls(expression, calls);
            }
        }
        Expression::Replace(first, second, third)
        | Expression::Substring(first, second, third)
        | Expression::SetIndex(first, second, third)
        | Expression::Insert(first, second, third) => {
            for expression in [first, second, third] {
                collect_expression_function_calls(expression, calls);
            }
        }
        Expression::TextPredicate(_, first, second) | Expression::TextSearch(_, first, second) => {
            collect_expression_function_calls(first, calls);
            collect_expression_function_calls(second, calls);
        }
        Expression::Value(_) => {}
    }
}

fn contains_void_builtin_call_in_value_argument(expression: &Expression) -> bool {
    fn visit(expression: &Expression, in_builtin_argument: bool) -> bool {
        match expression {
            Expression::FunctionCall(name, arguments) => {
                (in_builtin_argument
                    && is_reserved_function_name(name)
                    && !is_value_builtin_name(name))
                    || arguments.iter().any(|argument| visit(argument, false))
            }
            Expression::Add(expressions) | Expression::List(expressions) => expressions
                .iter()
                .any(|expression| visit(expression, in_builtin_argument)),
            Expression::Length(value)
            | Expression::Trim(value)
            | Expression::ToString(value)
            | Expression::NormalizeNfc(value)
            | Expression::ToNumber(value)
            | Expression::CanConvertToNumber(value)
            | Expression::ToUpper(value)
            | Expression::ToLower(value)
            | Expression::CopyList(value)
            | Expression::Pop(value)
            | Expression::Shift(value) => visit(value, true),
            Expression::Split(first, second)
            | Expression::Join(first, second)
            | Expression::RemoveAt(first, second)
            | Expression::Find(first, second)
            | Expression::FindLast(first, second)
            | Expression::Contains(first, second)
            | Expression::TextPredicate(_, first, second)
            | Expression::TextSearch(_, first, second) => visit(first, true) || visit(second, true),
            Expression::Replace(first, second, third)
            | Expression::Substring(first, second, third) => {
                visit(first, true) || visit(second, true) || visit(third, true)
            }
            Expression::Index(first, second) => {
                visit(first, in_builtin_argument) || visit(second, in_builtin_argument)
            }
            Expression::Slice(value, start, end) => {
                visit(value, in_builtin_argument)
                    || start
                        .as_deref()
                        .is_some_and(|expression| visit(expression, in_builtin_argument))
                    || end
                        .as_deref()
                        .is_some_and(|expression| visit(expression, in_builtin_argument))
            }
            Expression::SetIndex(first, second, third)
            | Expression::Insert(first, second, third) => {
                in_builtin_argument
                    || visit(first, in_builtin_argument)
                    || visit(second, in_builtin_argument)
                    || visit(third, in_builtin_argument)
            }
            Expression::Push(first, second)
            | Expression::Unshift(first, second)
            | Expression::RemoveValue(first, second) => {
                in_builtin_argument
                    || visit(first, in_builtin_argument)
                    || visit(second, in_builtin_argument)
            }
            Expression::Sort(value)
            | Expression::SortDescending(value)
            | Expression::Reverse(value)
            | Expression::Clear(value) => in_builtin_argument || visit(value, in_builtin_argument),
            Expression::Value(_) => false,
        }
    }

    visit(expression, false)
}

fn expression_contains_function_call(expression: &Expression) -> bool {
    let mut calls = Vec::new();
    collect_expression_function_calls(expression, &mut calls);
    !calls.is_empty()
}

fn collect_for_value_function_calls<'a>(
    value: &'a map::ForValue,
    calls: &mut Vec<(&'a str, &'a [Expression], bool)>,
) {
    match value {
        map::ForValue::Expression(expression) => {
            collect_expression_function_calls(expression, calls);
        }
        map::ForValue::Condition(condition) => {
            collect_condition_function_calls(condition, calls);
        }
    }
}

fn validate_function_call(
    program: &map::Program,
    row: usize,
    column: usize,
    name: &str,
    arguments: &[Expression],
    requires_return: bool,
) -> Result<(), CompileError> {
    let Some(function) = program.functions.get(name) else {
        return Err(function_call_error(
            row,
            column,
            format!("undefined function: {name}"),
        ));
    };
    let required = function
        .parameters
        .iter()
        .take_while(|parameter| parameter.default.is_none())
        .count();
    if arguments.len() < required || arguments.len() > function.parameters.len() {
        let expected = if required == function.parameters.len() {
            required.to_string()
        } else {
            format!("{required} to {}", function.parameters.len())
        };
        return Err(function_call_error(
            row,
            column,
            format!(
                "function {name} expects {expected} arguments; got {}",
                arguments.len()
            ),
        ));
    }
    if requires_return && !function.returns {
        return Err(function_call_error(
            row,
            column,
            format!("function {name} does not return a value"),
        ));
    }
    Ok(())
}

fn function_call_error(row: usize, column: usize, message: String) -> CompileError {
    CompileError::Map(map::MapError::Connections(vec![map::Diagnostic {
        row,
        column,
        message,
        hint: "".into(),
    }]))
}

fn validate_function_calls(program: &map::Program) -> Result<(), CompileError> {
    let mut maps = vec![program];
    maps.extend(
        program
            .function_order
            .iter()
            .filter_map(|name| program.functions.get(name))
            .map(|function| function.program.as_ref()),
    );
    for execution_map in maps {
        for node in &execution_map.nodes {
            let mut calls: Vec<(&str, &[Expression], bool)> = Vec::new();
            match &node.kind {
                map::BoxKind::Instruction(Instruction::Call(name, arguments)) => {
                    calls.push((name, arguments, false));
                }
                map::BoxKind::Instruction(
                    Instruction::Assign(_, expression, _, _)
                    | Instruction::Evaluate(expression)
                    | Instruction::ChirpValue(expression),
                )
                | map::BoxKind::Return(map::ReturnValue::Expression(expression)) => {
                    collect_expression_function_calls(expression, &mut calls);
                }
                map::BoxKind::Instruction(
                    Instruction::CallAssign(_, name, arguments, _, _)
                    | Instruction::ChirpCall(name, arguments),
                ) => calls.push((name, arguments, true)),
                map::BoxKind::Instruction(
                    Instruction::AssignCondition(_, condition, _, _)
                    | Instruction::ChirpCondition(condition),
                )
                | map::BoxKind::If(condition)
                | map::BoxKind::While(condition)
                | map::BoxKind::Return(map::ReturnValue::Condition(condition)) => {
                    collect_condition_function_calls(condition, &mut calls);
                }
                map::BoxKind::For {
                    initial,
                    condition,
                    update,
                    ..
                } => {
                    collect_for_value_function_calls(initial, &mut calls);
                    collect_condition_function_calls(condition, &mut calls);
                    collect_for_value_function_calls(update, &mut calls);
                }
                map::BoxKind::Each { expression, .. } => {
                    collect_expression_function_calls(expression, &mut calls);
                }
                map::BoxKind::Return(map::ReturnValue::FunctionCall(name, arguments)) => {
                    calls.push((name, arguments, true));
                }
                _ => {}
            }
            let mut nested_calls = Vec::new();
            for (_, arguments, _) in &calls {
                for argument in *arguments {
                    collect_expression_function_calls(argument, &mut nested_calls);
                }
            }
            calls.extend(nested_calls);
            for (name, arguments, requires_return) in calls {
                validate_function_call(
                    program,
                    node.row as usize + 2,
                    node.left as usize + 1,
                    name,
                    arguments,
                    requires_return,
                )?;
            }
        }
    }
    for function_name in &program.function_order {
        let function = program
            .functions
            .get(function_name)
            .expect("function order contains every parsed function");
        for parameter in &function.parameters {
            let Some(DefaultExpression::FunctionCall(expression)) = &parameter.default else {
                continue;
            };
            let mut calls = Vec::new();
            collect_expression_function_calls(expression, &mut calls);
            let (row, column) = parameter
                .default_position
                .expect("default expressions have source positions");
            if calls
                .iter()
                .any(|(name, _, _)| is_reserved_function_name(name))
            {
                if contains_void_builtin_call_in_value_argument(expression) {
                    return Err(CompileError::Source(format!(
                        "line {row}: unsupported or invalid builtin argument"
                    )));
                }
                return Err(function_call_error(
                    row,
                    column,
                    "invalid or reserved function or parameter name; expected a supported default expression: unsupported or invalid expression".into(),
                ));
            }
            for (name, arguments, requires_return) in calls {
                validate_function_call(program, row, column, name, arguments, requires_return)?;
            }
        }
    }
    Ok(())
}

fn assignment_target(instruction: &Instruction) -> Option<(&str, bool, bool)> {
    match instruction {
        Instruction::Assign(name, _, shared, local)
        | Instruction::AssignCondition(name, _, shared, local)
        | Instruction::CallAssign(name, _, _, shared, local) => Some((name, *shared, *local)),
        _ => None,
    }
}

fn collect_local_declarations(
    execution_map: &map::Program,
    parameters: &[FunctionParameter],
) -> Result<HashSet<String>, CompileError> {
    let mut declared = HashSet::new();
    for node in &execution_map.nodes {
        let map::BoxKind::Instruction(instruction) = &node.kind else {
            continue;
        };
        let Some((name, _, true)) = assignment_target(instruction) else {
            continue;
        };
        let error = if is_reserved_function_name(name) {
            Some(format!("reserved variable name: {name}"))
        } else if parameters.iter().any(|parameter| parameter.name == name) {
            Some(format!(
                "local name conflicts with a parameter or reserved name: {name}"
            ))
        } else if !declared.insert(name) {
            Some(format!("duplicate local declaration: {name}"))
        } else {
            None
        };
        if let Some(message) = error {
            return Err(CompileError::Source(format!(
                "line {}: {message}",
                node.row as usize + 2
            )));
        }
    }
    Ok(declared.into_iter().map(str::to_owned).collect())
}

fn collect_shared_expression_names(expression: &Expression, names: &mut HashSet<String>) {
    match expression {
        Expression::Value(Value::Shared(name)) => {
            names.insert(name.clone());
        }
        Expression::Value(_) => {}
        Expression::FunctionCall(_, expressions)
        | Expression::Add(expressions)
        | Expression::List(expressions) => {
            for expression in expressions {
                collect_shared_expression_names(expression, names);
            }
        }
        Expression::Length(value)
        | Expression::Trim(value)
        | Expression::ToString(value)
        | Expression::ToUpper(value)
        | Expression::ToLower(value)
        | Expression::NormalizeNfc(value)
        | Expression::ToNumber(value)
        | Expression::CanConvertToNumber(value)
        | Expression::Sort(value)
        | Expression::SortDescending(value)
        | Expression::CopyList(value)
        | Expression::Pop(value)
        | Expression::Shift(value)
        | Expression::Reverse(value)
        | Expression::Clear(value) => {
            collect_shared_expression_names(value, names);
        }
        Expression::Split(first, second)
        | Expression::Join(first, second)
        | Expression::Index(first, second)
        | Expression::Push(first, second)
        | Expression::Unshift(first, second)
        | Expression::RemoveValue(first, second)
        | Expression::RemoveAt(first, second)
        | Expression::Find(first, second)
        | Expression::FindLast(first, second)
        | Expression::Contains(first, second) => {
            collect_shared_expression_names(first, names);
            collect_shared_expression_names(second, names);
        }
        Expression::Replace(first, second, third)
        | Expression::Substring(first, second, third)
        | Expression::SetIndex(first, second, third)
        | Expression::Insert(first, second, third) => {
            collect_shared_expression_names(first, names);
            collect_shared_expression_names(second, names);
            collect_shared_expression_names(third, names);
        }
        Expression::TextPredicate(_, first, second) | Expression::TextSearch(_, first, second) => {
            collect_shared_expression_names(first, names);
            collect_shared_expression_names(second, names);
        }
        Expression::Slice(value, start, end) => {
            for expression in [Some(value.as_ref()), start.as_deref(), end.as_deref()]
                .into_iter()
                .flatten()
            {
                collect_shared_expression_names(expression, names);
            }
        }
    }
}

fn collect_shared_condition_names(condition: &Condition, names: &mut HashSet<String>) {
    match condition {
        Condition::FunctionCall(_, arguments) => {
            for argument in arguments {
                collect_shared_expression_names(argument, names);
            }
        }
        Condition::Compare(expressions, _) => {
            for expression in expressions {
                collect_shared_expression_names(expression, names);
            }
        }
        Condition::CompareWithCalls(operands, _) => {
            for operand in operands {
                match operand {
                    ComparisonOperand::Expression(expression) => {
                        collect_shared_expression_names(expression, names);
                    }
                    ComparisonOperand::FunctionCall(_, arguments) => {
                        for argument in arguments {
                            collect_shared_expression_names(argument, names);
                        }
                    }
                }
            }
        }
        Condition::And(conditions) | Condition::Or(conditions) => {
            for condition in conditions {
                collect_shared_condition_names(condition, names);
            }
        }
        Condition::Not(condition) => collect_shared_condition_names(condition, names),
        Condition::ValuePredicate(expression) => {
            collect_shared_expression_names(expression, names);
        }
        Condition::Literal(_) | Condition::BooleanVariable(_) => {}
    }
}

fn collect_shared_for_value_names(value: &map::ForValue, names: &mut HashSet<String>) {
    match value {
        map::ForValue::Expression(expression) => collect_shared_expression_names(expression, names),
        map::ForValue::Condition(condition) => collect_shared_condition_names(condition, names),
    }
}

fn expression_reads_variable(expression: &Expression, target: &str) -> bool {
    match expression {
        Expression::Value(Value::Variable(name) | Value::Shared(name)) => name == target,
        Expression::Value(_) => false,
        Expression::FunctionCall(_, expressions)
        | Expression::Add(expressions)
        | Expression::List(expressions) => expressions
            .iter()
            .any(|expression| expression_reads_variable(expression, target)),
        Expression::Length(value)
        | Expression::Trim(value)
        | Expression::ToString(value)
        | Expression::ToUpper(value)
        | Expression::ToLower(value)
        | Expression::NormalizeNfc(value)
        | Expression::ToNumber(value)
        | Expression::CanConvertToNumber(value)
        | Expression::Sort(value)
        | Expression::SortDescending(value)
        | Expression::CopyList(value)
        | Expression::Pop(value)
        | Expression::Shift(value)
        | Expression::Reverse(value)
        | Expression::Clear(value) => expression_reads_variable(value, target),
        Expression::Split(first, second)
        | Expression::Join(first, second)
        | Expression::Index(first, second)
        | Expression::Push(first, second)
        | Expression::Unshift(first, second)
        | Expression::RemoveValue(first, second)
        | Expression::RemoveAt(first, second)
        | Expression::Find(first, second)
        | Expression::FindLast(first, second)
        | Expression::Contains(first, second) => {
            expression_reads_variable(first, target) || expression_reads_variable(second, target)
        }
        Expression::Replace(first, second, third)
        | Expression::Substring(first, second, third)
        | Expression::SetIndex(first, second, third)
        | Expression::Insert(first, second, third) => {
            expression_reads_variable(first, target)
                || expression_reads_variable(second, target)
                || expression_reads_variable(third, target)
        }
        Expression::TextPredicate(_, first, second) | Expression::TextSearch(_, first, second) => {
            expression_reads_variable(first, target) || expression_reads_variable(second, target)
        }
        Expression::Slice(value, start, end) => {
            expression_reads_variable(value, target)
                || start
                    .as_deref()
                    .is_some_and(|expression| expression_reads_variable(expression, target))
                || end
                    .as_deref()
                    .is_some_and(|expression| expression_reads_variable(expression, target))
        }
    }
}

fn condition_reads_variable(condition: &Condition, target: &str) -> bool {
    match condition {
        Condition::Literal(_) => false,
        Condition::BooleanVariable(name) => name == target,
        Condition::FunctionCall(_, arguments) => arguments
            .iter()
            .any(|argument| expression_reads_variable(argument, target)),
        Condition::ValuePredicate(expression) => expression_reads_variable(expression, target),
        Condition::Compare(expressions, _) => expressions
            .iter()
            .any(|expression| expression_reads_variable(expression, target)),
        Condition::CompareWithCalls(operands, _) => operands.iter().any(|operand| match operand {
            ComparisonOperand::Expression(expression) => {
                expression_reads_variable(expression, target)
            }
            ComparisonOperand::FunctionCall(_, arguments) => arguments
                .iter()
                .any(|argument| expression_reads_variable(argument, target)),
        }),
        Condition::And(conditions) | Condition::Or(conditions) => conditions
            .iter()
            .any(|condition| condition_reads_variable(condition, target)),
        Condition::Not(condition) => condition_reads_variable(condition, target),
    }
}

fn for_value_reads_variable(value: &map::ForValue, target: &str) -> bool {
    match value {
        map::ForValue::Expression(expression) => expression_reads_variable(expression, target),
        map::ForValue::Condition(condition) => condition_reads_variable(condition, target),
    }
}

fn node_reads_variable(kind: &map::BoxKind, target: &str) -> bool {
    match kind {
        map::BoxKind::Instruction(instruction) => match instruction {
            Instruction::Assign(_, expression, _, _)
            | Instruction::Evaluate(expression)
            | Instruction::ChirpValue(expression) => expression_reads_variable(expression, target),
            Instruction::AssignCondition(_, condition, _, _)
            | Instruction::ChirpCondition(condition) => condition_reads_variable(condition, target),
            Instruction::Call(_, arguments)
            | Instruction::CallAssign(_, _, arguments, _, _)
            | Instruction::ChirpCall(_, arguments) => arguments
                .iter()
                .any(|argument| expression_reads_variable(argument, target)),
            Instruction::Else
            | Instruction::Break
            | Instruction::Continue
            | Instruction::Eat(..)
            | Instruction::ChirpText(_) => false,
        },
        map::BoxKind::If(condition) | map::BoxKind::While(condition) => {
            condition_reads_variable(condition, target)
        }
        map::BoxKind::For {
            initial,
            condition,
            update,
            ..
        } => {
            for_value_reads_variable(initial, target)
                || condition_reads_variable(condition, target)
                || for_value_reads_variable(update, target)
        }
        map::BoxKind::Each { expression, .. } => expression_reads_variable(expression, target),
        map::BoxKind::Return(value) => match value {
            map::ReturnValue::Void => false,
            map::ReturnValue::Expression(expression) => {
                expression_reads_variable(expression, target)
            }
            map::ReturnValue::Condition(condition) => condition_reads_variable(condition, target),
            map::ReturnValue::FunctionCall(_, arguments) => arguments
                .iter()
                .any(|argument| expression_reads_variable(argument, target)),
        },
        map::BoxKind::Eat { .. }
        | map::BoxKind::Break { .. }
        | map::BoxKind::Continue { .. }
        | map::BoxKind::Start
        | map::BoxKind::End
        | map::BoxKind::Label(_) => false,
    }
}

fn validate_loop_variable_references(
    execution_map: &map::Program,
    shared_names: &HashSet<String>,
) -> Result<(), CompileError> {
    let mut scoped_nodes: HashMap<String, HashSet<usize>> = HashMap::new();
    for (loop_index, node) in execution_map.nodes.iter().enumerate() {
        let variable = match &node.kind {
            map::BoxKind::For {
                variable, initial, ..
            } => {
                if for_value_reads_variable(initial, variable) {
                    return Err(CompileError::Source(format!(
                        "line {}: for initialization cannot read its loop variable {variable}",
                        node.row as usize + 2
                    )));
                }
                variable
            }
            map::BoxKind::Each { variable, .. } => variable,
            _ => continue,
        };
        let scope = scoped_nodes.entry(variable.clone()).or_default();
        scope.insert(loop_index);
        let mut pending = node.exits[0].into_iter().collect::<Vec<_>>();
        while let Some(index) = pending.pop() {
            if index == loop_index || !scope.insert(index) {
                continue;
            }
            pending.extend(execution_map.nodes[index].exits.into_iter().flatten());
        }
    }
    for (index, node) in execution_map.nodes.iter().enumerate() {
        for (variable, scope) in &scoped_nodes {
            if shared_names.contains(variable)
                || scope.contains(&index)
                || !node_reads_variable(&node.kind, variable)
            {
                continue;
            }
            return Err(CompileError::Source(format!(
                "line {}: for control variable is out of scope: {variable}",
                node.row as usize + 2
            )));
        }
    }
    Ok(())
}

fn collect_instruction_shared_names(instruction: &Instruction, names: &mut HashSet<String>) {
    if let Some((target, true, _)) = assignment_target(instruction) {
        names.insert(target.to_owned());
    }
    match instruction {
        Instruction::Assign(_, expression, _, _) => {
            collect_shared_expression_names(expression, names);
        }
        Instruction::CallAssign(_, _, arguments, _, _) => {
            for argument in arguments {
                collect_shared_expression_names(argument, names);
            }
        }
        Instruction::AssignCondition(_, condition, _, _) => {
            collect_shared_condition_names(condition, names);
        }
        Instruction::Call(_, arguments) | Instruction::ChirpCall(_, arguments) => {
            for argument in arguments {
                collect_shared_expression_names(argument, names);
            }
        }
        Instruction::Evaluate(expression) | Instruction::ChirpValue(expression) => {
            collect_shared_expression_names(expression, names);
        }
        Instruction::ChirpCondition(condition) => {
            collect_shared_condition_names(condition, names);
        }
        Instruction::Eat(..)
        | Instruction::ChirpText(_)
        | Instruction::Else
        | Instruction::Break
        | Instruction::Continue => {}
    }
}

fn collect_default_shared_names(expression: &DefaultExpression, names: &mut HashSet<String>) {
    match expression {
        DefaultExpression::Value(DefaultValue::Shared(name)) => {
            names.insert(name.clone());
        }
        DefaultExpression::Value(_) => {}
        DefaultExpression::Builtin(expression) => {
            collect_shared_expression_names(expression, names);
        }
        DefaultExpression::FunctionCall(expression) => {
            collect_shared_expression_names(expression, names);
        }
        DefaultExpression::Add(expressions) => {
            for expression in expressions {
                collect_default_shared_names(expression, names);
            }
        }
    }
}

fn validate_loop_variable_names(
    execution_map: &map::Program,
    parameters: &[FunctionParameter],
) -> Result<(), CompileError> {
    for node in &execution_map.nodes {
        let variable = match &node.kind {
            map::BoxKind::For { variable, .. } | map::BoxKind::Each { variable, .. } => variable,
            _ => continue,
        };
        if execution_map.local_names.contains(variable)
            || parameters
                .iter()
                .any(|parameter| parameter.name == *variable)
        {
            return Err(CompileError::Source(format!(
                "line {}: for control variable conflicts with a parameter or local name: {variable}",
                node.row as usize + 2
            )));
        }
    }
    Ok(())
}

fn validate_implicit_function_local_loop_names(
    execution_map: &map::Program,
    shared_names: &HashSet<String>,
) -> Result<(), CompileError> {
    for node in &execution_map.nodes {
        let variable = match &node.kind {
            map::BoxKind::For { variable, .. } | map::BoxKind::Each { variable, .. } => variable,
            _ => continue,
        };
        let conflicts = !shared_names.contains(variable)
            && execution_map.nodes.iter().any(|candidate| {
                let map::BoxKind::Instruction(instruction) = &candidate.kind else {
                    return false;
                };
                assignment_target(instruction)
                    .is_some_and(|(name, shared, local)| name == variable && !shared && !local)
            });
        if conflicts {
            return Err(CompileError::Source(format!(
                "line {}: for control variable conflicts with a parameter or local name: {variable}",
                node.row as usize + 2
            )));
        }
    }
    Ok(())
}

fn collect_map_shared_names(execution_map: &map::Program, names: &mut HashSet<String>) {
    for node in &execution_map.nodes {
        match &node.kind {
            map::BoxKind::Instruction(instruction) => {
                collect_instruction_shared_names(instruction, names);
            }
            map::BoxKind::Eat {
                destination,
                shared: true,
            } => {
                names.insert(destination.clone());
            }
            map::BoxKind::If(condition)
            | map::BoxKind::While(condition)
            | map::BoxKind::Return(map::ReturnValue::Condition(condition)) => {
                collect_shared_condition_names(condition, names);
            }
            map::BoxKind::For {
                initial,
                condition,
                update,
                ..
            } => {
                collect_shared_for_value_names(initial, names);
                collect_shared_condition_names(condition, names);
                collect_shared_for_value_names(update, names);
            }
            map::BoxKind::Each { expression, .. } => {
                collect_shared_expression_names(expression, names);
            }
            map::BoxKind::Return(map::ReturnValue::Expression(expression)) => {
                collect_shared_expression_names(expression, names);
            }
            map::BoxKind::Return(map::ReturnValue::FunctionCall(_, arguments)) => {
                for argument in arguments {
                    collect_shared_expression_names(argument, names);
                }
            }
            _ => {}
        }
    }
}

fn collect_variable_scopes(program: &mut map::Program) -> Result<(), CompileError> {
    program.local_names = collect_local_declarations(program, &[])?;
    validate_loop_variable_names(program, &[])?;
    for name in program.function_order.clone() {
        let function = program
            .functions
            .get_mut(&name)
            .expect("function name exists");
        function.program.local_names =
            collect_local_declarations(&function.program, &function.parameters)?;
        validate_loop_variable_names(&function.program, &function.parameters)?;
    }

    let mut shared_names = HashSet::new();
    for node in &program.nodes {
        match &node.kind {
            map::BoxKind::Instruction(instruction) => {
                collect_instruction_shared_names(instruction, &mut shared_names);
                if let Some((name, shared, local)) = assignment_target(instruction) {
                    if !shared && !local && !program.local_names.contains(name) {
                        shared_names.insert(name.to_owned());
                    }
                }
            }
            map::BoxKind::Eat {
                destination,
                shared,
            } => {
                if *shared || !program.local_names.contains(destination) {
                    shared_names.insert(destination.clone());
                }
            }
            _ => {}
        }
    }
    for function in program.functions.values() {
        for parameter in &function.parameters {
            if let Some(default) = &parameter.default {
                collect_default_shared_names(default, &mut shared_names);
            }
        }
        collect_map_shared_names(&function.program, &mut shared_names);
    }
    program.shared_names = shared_names;

    validate_loop_variable_references(program, &program.shared_names)?;
    for function in program.functions.values() {
        validate_implicit_function_local_loop_names(&function.program, &program.shared_names)?;
        validate_loop_variable_references(&function.program, &program.shared_names)?;
    }

    let shared_names = program.shared_names.clone();
    for function in program.functions.values_mut() {
        let parameters: HashSet<_> = function
            .parameters
            .iter()
            .map(|parameter| parameter.name.as_str())
            .collect();
        let mut automatic_local_names = HashSet::new();
        for node in &function.program.nodes {
            match &node.kind {
                map::BoxKind::Instruction(instruction) => {
                    if let Some((name, shared, local)) = assignment_target(instruction) {
                        if !shared && !local {
                            automatic_local_names.insert(name.to_owned());
                        }
                    }
                }
                map::BoxKind::Eat {
                    destination,
                    shared: false,
                } => {
                    automatic_local_names.insert(destination.clone());
                }
                _ => {}
            }
        }
        automatic_local_names.retain(|name| {
            !shared_names.contains(name)
                && !function.program.local_names.contains(name)
                && !parameters.contains(name.as_str())
        });
        function.program.automatic_local_names = automatic_local_names;
    }
    Ok(())
}

#[cfg(test)]
fn compile(source: &str) -> Result<map::Program, String> {
    compile_with_warnings(source, &mut Vec::new()).map_err(|error| match error {
        CompileError::Source(message) | CompileError::Map(map::MapError::Message(message)) => {
            message
        }
        CompileError::Map(map::MapError::Diagnostics { message, .. }) => message.into(),
        CompileError::Map(map::MapError::Connections(errors)) => errors
            .into_iter()
            .map(|error| error.message)
            .collect::<Vec<_>>()
            .join("\n"),
    })
}

fn is_identifier(name: &str) -> bool {
    let mut bytes = name.bytes();
    matches!(bytes.next(), Some(b'a'..=b'z' | b'A'..=b'Z' | b'_'))
        && bytes.all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

fn is_reserved_function_name(name: &str) -> bool {
    matches!(
        name,
        "start"
            | "end"
            | "chirp"
            | "while"
            | "for"
            | "if"
            | "else"
            | "web"
            | "function"
            | "return"
            | "weave"
            | "publish"
            | "true"
            | "false"
            | "local"
            | "eat"
            | "input"
            | "done"
            | "coffee"
            | "cf"
            | "home"
            | "fly"
            | "push"
            | "unshift"
            | "removeValue"
            | "insert"
            | "sort"
            | "sortDescending"
            | "reverse"
            | "clear"
            | "copyList"
            | "pop"
            | "shift"
            | "removeAt"
            | "find"
            | "findLast"
            | "contains"
            | "length"
            | "toNumber"
            | "canConvertToNumber"
            | "toString"
            | "trim"
            | "containsText"
            | "startsWith"
            | "endsWith"
            | "findText"
            | "findTextLast"
            | "substring"
            | "replace"
            | "split"
            | "join"
            | "toUpper"
            | "toLower"
    )
}

pub(crate) fn parse_eat_instruction(input: &str) -> Result<Option<(String, bool)>, String> {
    let Some(rest) = input.strip_prefix("eat ") else {
        return Ok(None);
    };
    let fields: Vec<_> = rest.split(' ').filter(|field| !field.is_empty()).collect();
    let shared;
    let destination;
    match fields.as_slice() {
        [fly, "as", name] if *fly == "🪰" || *fly == "fly" => {
            shared = false;
            destination = *name;
        }
        [fly, "as", "web", name] if *fly == "🪰" || *fly == "fly" => {
            shared = true;
            destination = *name;
        }
        _ => return Err("unsupported or invalid input box".into()),
    }
    if !is_identifier(destination) {
        return Err("invalid input destination".into());
    }
    Ok(Some((destination.to_owned(), shared)))
}

fn assignment_parts_with_scope(body: &str) -> Option<(&str, &str, bool, bool)> {
    let (target, expression) = body.split_once('=')?;
    let target = target.trim_matches(' ');
    let (name, shared, local) = if let Some(rest) = target.strip_prefix("web ") {
        (rest.trim_start_matches(' '), true, false)
    } else if let Some(rest) = target.strip_prefix("🕸 ") {
        (rest.trim_start_matches(' '), true, false)
    } else if let Some(rest) = target.strip_prefix("local ") {
        (rest.trim_start_matches(' '), false, true)
    } else {
        (target, false, false)
    };
    is_identifier(name).then_some((name, expression.trim_matches(' '), shared, local))
}

fn assignment_parts(body: &str) -> Option<(&str, &str)> {
    let (name, expression, _, _) = assignment_parts_with_scope(body)?;
    Some((name, expression))
}

fn assignment_variables(
    target: &str,
    shared: bool,
    local_initialization: bool,
    variables: &HashMap<String, RuntimeValue>,
    globals: &HashMap<String, RuntimeValue>,
) -> Option<HashMap<String, RuntimeValue>> {
    if !shared && !local_initialization {
        return None;
    }
    let mut assignment_variables = variables.clone();
    if shared || !variables.contains_key(target) {
        if let Some(value) = globals.get(target) {
            assignment_variables.insert(target.to_owned(), value.clone());
        } else {
            assignment_variables.remove(target);
        }
    }
    Some(assignment_variables)
}

fn synchronize_main_locals(
    locals: &mut HashMap<String, RuntimeValue>,
    globals: &HashMap<String, RuntimeValue>,
    local_names: &HashSet<String>,
    active_for_loops: &ActiveForLoops,
) {
    locals.retain(|name, _| local_names.contains(name));
    for (name, value) in globals {
        if !local_names.contains(name) {
            locals.insert(name.clone(), value.clone());
        }
    }
    for (name, value) in active_for_loops.values() {
        locals.insert(name.clone(), value.clone());
    }
}

fn assign_function_value(
    target: &str,
    explicitly_shared: bool,
    value: RuntimeValue,
    variables: &mut HashMap<String, RuntimeValue>,
    globals: &mut HashMap<String, RuntimeValue>,
    program: &map::Program,
    function: &map::Function,
    execution_map: &map::Program,
) {
    let parameter = function
        .parameters
        .iter()
        .any(|parameter| parameter.name == target);
    let local = execution_map.local_names.contains(target)
        || execution_map.automatic_local_names.contains(target);
    if explicitly_shared || (!parameter && !local && program.shared_names.contains(target)) {
        globals.insert(target.to_owned(), value.clone());
    }
    if !explicitly_shared || (!parameter && !local) {
        variables.insert(target.to_owned(), value);
    }
}

fn synchronize_function_globals(
    variables: &mut HashMap<String, RuntimeValue>,
    globals: &HashMap<String, RuntimeValue>,
    program: &map::Program,
    function: &map::Function,
    execution_map: &map::Program,
) {
    for (name, value) in globals {
        let parameter = function
            .parameters
            .iter()
            .any(|parameter| parameter.name == *name);
        let local = execution_map.local_names.contains(name)
            || execution_map.automatic_local_names.contains(name);
        if !parameter && !local && program.shared_names.contains(name) {
            variables.insert(name.clone(), value.clone());
        }
    }
}

fn parse_value(value: &str) -> Result<Value, String> {
    if !value.is_empty() && value.bytes().all(|b| b.is_ascii_digit()) {
        let significant = value.trim_start_matches('0');
        if significant.len() > MAX_INTEGER_SIGNIFICANT_DIGITS {
            return Err("integer literal exceeds 34 significant digits".into());
        }
        let normalized = if significant.is_empty() {
            "0"
        } else {
            significant
        };
        Ok(Value::Integer(normalized.into()))
    } else if is_identifier(value) {
        Ok(Value::Variable(value.into()))
    } else {
        Err("expected a non-negative integer literal or variable name".into())
    }
}

fn parse_experimental_value(input: &str) -> Result<Value, String> {
    let input = input.trim_matches(' ');
    if let Some(literal) = input.strip_prefix('"') {
        let (value, remainder) = parse_string(literal).map_err(|error| error.message)?;
        if remainder.is_empty() {
            return Ok(Value::String(value));
        }
        return Err("unexpected text after string literal".into());
    }
    if input == "true" || input == "false" {
        return Ok(Value::Boolean(input == "true"));
    }
    if let Some(name) = input
        .strip_prefix("web ")
        .or_else(|| input.strip_prefix("🕸 "))
    {
        let name = name.trim_start_matches(' ');
        return is_identifier(name)
            .then(|| Value::Shared(name.to_owned()))
            .ok_or_else(|| "expected a shared variable name".into());
    }
    parse_value(input)
}

fn parse_expression(input: &str) -> Result<Expression, String> {
    match input.split_once('+') {
        Some((left, right)) => Ok(Expression::Add(vec![
            Expression::Value(parse_value(left.trim_matches(' '))?),
            Expression::Value(parse_value(right.trim_matches(' '))?),
        ])),
        None => Ok(Expression::Value(parse_value(input.trim_matches(' '))?)),
    }
}

fn parse_experimental_expression(input: &str) -> Result<Expression, String> {
    parse_experimental_expression_at(input, 0)
}

fn parse_experimental_expression_at(input: &str, depth: usize) -> Result<Expression, String> {
    let input = input.trim_matches(' ');
    if input.is_empty() {
        return Err("expected a numeric expression".into());
    }
    if depth > MAX_EXPRESSION_NESTING_DEPTH {
        return Err("expression nesting exceeds 256".into());
    }
    if let Some(inner) = strip_outer_parentheses(input)? {
        return parse_experimental_expression_at(inner, depth + 1);
    }
    if let Some(terms) = split_expression_terms(input, '+')? {
        return terms
            .into_iter()
            .map(|term| parse_experimental_expression_at(term, depth))
            .collect::<Result<Vec<_>, _>>()
            .map(Expression::Add);
    }
    if let Some(expression) = parse_list_literal(input)? {
        return Ok(expression);
    }
    if let Some(expression) = parse_value_builtin_call(input)? {
        return Ok(expression);
    }
    if let Some((base, start, end)) = parse_slice_parts(input) {
        return Ok(Expression::Slice(
            Box::new(parse_function_argument_expression(base)?),
            start
                .map(|start| parse_function_argument_expression(start).map(Box::new))
                .transpose()?,
            end.map(|end| parse_function_argument_expression(end).map(Box::new))
                .transpose()?,
        ));
    }
    if let Some((base, index)) = parse_index_parts(input) {
        return Ok(Expression::Index(
            Box::new(parse_experimental_expression_at(base, depth + 1)?),
            Box::new(parse_experimental_expression_at(index, depth + 1)?),
        ));
    }
    Ok(Expression::Value(parse_experimental_value(input)?))
}

fn parse_bracket_access_parts(input: &str) -> Option<(&str, &str)> {
    let input = input.trim_matches(' ');
    if !input.ends_with(']') {
        return None;
    }
    let mut brackets = Vec::new();
    let mut quoted = false;
    let mut escaped = false;
    let mut matching_open = None;
    for (index, ch) in input.char_indices() {
        if quoted {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                quoted = false;
            }
        } else {
            match ch {
                '"' => quoted = true,
                '[' => brackets.push(index),
                ']' => {
                    let opening = brackets.pop()?;
                    if index == input.len() - 1 {
                        matching_open = Some(opening);
                    }
                }
                _ => {}
            }
        }
    }
    if quoted || !brackets.is_empty() {
        return None;
    }
    let opening = matching_open?;
    let base = input[..opening].trim_matches(' ');
    let contents = input[opening + 1..input.len() - 1].trim_matches(' ');
    (!base.is_empty()).then_some((base, contents))
}

fn top_level_slice_separator(contents: &str) -> Result<Option<usize>, ()> {
    let mut parentheses = 0usize;
    let mut brackets = 0usize;
    let mut quoted = false;
    let mut escaped = false;
    let mut separator = None;
    for (index, ch) in contents.char_indices() {
        if quoted {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                quoted = false;
            }
        } else {
            match ch {
                '"' => quoted = true,
                '(' => parentheses += 1,
                ')' => parentheses = parentheses.checked_sub(1).ok_or(())?,
                '[' => brackets += 1,
                ']' => brackets = brackets.checked_sub(1).ok_or(())?,
                ':' if parentheses == 0 && brackets == 0 => {
                    if separator.replace(index).is_some() {
                        return Err(());
                    }
                }
                _ => {}
            }
        }
    }
    if quoted || parentheses != 0 || brackets != 0 {
        Err(())
    } else {
        Ok(separator)
    }
}

fn parse_slice_parts(input: &str) -> Option<(&str, Option<&str>, Option<&str>)> {
    let (base, contents) = parse_bracket_access_parts(input)?;
    let separator = top_level_slice_separator(contents).ok()??;
    let start = contents[..separator].trim_matches(' ');
    let end = contents[separator + 1..].trim_matches(' ');
    Some((
        base,
        (!start.is_empty()).then_some(start),
        (!end.is_empty()).then_some(end),
    ))
}

fn parse_index_parts(input: &str) -> Option<(&str, &str)> {
    let (base, index) = parse_bracket_access_parts(input)?;
    let separator = top_level_slice_separator(index).ok()?;
    if index.is_empty() || separator.is_some() {
        return None;
    }
    Some((base, index))
}

fn parse_function_call(input: &str) -> Result<Option<(String, Vec<Expression>)>, String> {
    let Some((name, arguments)) = parse_call_parts(input)? else {
        return Ok(None);
    };
    if matches!(
        name.as_str(),
        "length"
            | "trim"
            | "toString"
            | "normalizeNFC"
            | "replace"
            | "substring"
            | "containsText"
            | "startsWith"
            | "endsWith"
            | "findText"
            | "findTextLast"
            | "split"
            | "join"
            | "copyList"
            | "pop"
            | "shift"
            | "removeAt"
            | "find"
            | "findLast"
            | "contains"
            | "toUpper"
            | "toLower"
            | "toNumber"
            | "canConvertToNumber"
    ) {
        return Ok(None);
    }
    Ok(Some((name, arguments)))
}

fn parse_value_builtin_call(input: &str) -> Result<Option<Expression>, String> {
    let Some((name, arguments)) = parse_call_parts(input)? else {
        return Ok(None);
    };
    if !is_value_builtin_name(&name) {
        return Ok(None);
    }
    Ok(Some(build_value_builtin_expression(name, arguments)?))
}

fn is_value_builtin_name(name: &str) -> bool {
    matches!(
        name,
        "length"
            | "trim"
            | "toString"
            | "normalizeNFC"
            | "replace"
            | "substring"
            | "containsText"
            | "startsWith"
            | "endsWith"
            | "findText"
            | "findTextLast"
            | "split"
            | "join"
            | "copyList"
            | "pop"
            | "shift"
            | "removeAt"
            | "find"
            | "findLast"
            | "contains"
            | "toUpper"
            | "toLower"
            | "toNumber"
            | "canConvertToNumber"
    )
}

fn build_value_builtin_expression(
    name: String,
    arguments: Vec<Expression>,
) -> Result<Expression, String> {
    let expected_arity = match name.as_str() {
        "replace" | "substring" => 3,
        "split" | "join" | "removeAt" | "find" | "findLast" | "contains" => 2,
        "containsText" | "startsWith" | "endsWith" | "findText" | "findTextLast" => 2,
        _ => 1,
    };
    if arguments.len() != expected_arity {
        let expected = match expected_arity {
            1 => "one supported argument".to_owned(),
            count => format!("{count} supported arguments"),
        };
        return Err(format!("{name} expects exactly {expected}"));
    }
    let mut arguments = arguments.into_iter();
    let expression = match name.as_str() {
        "length" => Expression::Length(Box::new(arguments.next().expect("one argument"))),
        "split" => Expression::Split(
            Box::new(arguments.next().expect("two arguments")),
            Box::new(arguments.next().expect("two arguments")),
        ),
        "join" => Expression::Join(
            Box::new(arguments.next().expect("two arguments")),
            Box::new(arguments.next().expect("two arguments")),
        ),
        "copyList" => Expression::CopyList(Box::new(arguments.next().expect("one argument"))),
        "pop" => Expression::Pop(Box::new(arguments.next().expect("one argument"))),
        "shift" => Expression::Shift(Box::new(arguments.next().expect("one argument"))),
        "removeAt" => Expression::RemoveAt(
            Box::new(arguments.next().expect("two arguments")),
            Box::new(arguments.next().expect("two arguments")),
        ),
        "find" => Expression::Find(
            Box::new(arguments.next().expect("two arguments")),
            Box::new(arguments.next().expect("two arguments")),
        ),
        "findLast" => Expression::FindLast(
            Box::new(arguments.next().expect("two arguments")),
            Box::new(arguments.next().expect("two arguments")),
        ),
        "contains" => Expression::Contains(
            Box::new(arguments.next().expect("two arguments")),
            Box::new(arguments.next().expect("two arguments")),
        ),
        "toUpper" => Expression::ToUpper(Box::new(arguments.next().expect("one argument"))),
        "toLower" => Expression::ToLower(Box::new(arguments.next().expect("one argument"))),
        "trim" => Expression::Trim(Box::new(arguments.next().expect("one argument"))),
        "toString" => Expression::ToString(Box::new(arguments.next().expect("one argument"))),
        "normalizeNFC" => {
            Expression::NormalizeNfc(Box::new(arguments.next().expect("one argument")))
        }
        "toNumber" => Expression::ToNumber(Box::new(arguments.next().expect("one argument"))),
        "canConvertToNumber" => {
            Expression::CanConvertToNumber(Box::new(arguments.next().expect("one argument")))
        }
        "replace" => Expression::Replace(
            Box::new(arguments.next().expect("three arguments")),
            Box::new(arguments.next().expect("three arguments")),
            Box::new(arguments.next().expect("three arguments")),
        ),
        "substring" => Expression::Substring(
            Box::new(arguments.next().expect("three arguments")),
            Box::new(arguments.next().expect("three arguments")),
            Box::new(arguments.next().expect("three arguments")),
        ),
        "containsText" | "startsWith" | "endsWith" => {
            let predicate = match name.as_str() {
                "containsText" => TextPredicate::Contains,
                "startsWith" => TextPredicate::StartsWith,
                "endsWith" => TextPredicate::EndsWith,
                _ => unreachable!("matched text predicate builtin"),
            };
            Expression::TextPredicate(
                predicate,
                Box::new(arguments.next().expect("two arguments")),
                Box::new(arguments.next().expect("two arguments")),
            )
        }
        "findText" | "findTextLast" => {
            let search = if name == "findText" {
                TextSearch::First
            } else {
                TextSearch::Last
            };
            Expression::TextSearch(
                search,
                Box::new(arguments.next().expect("two arguments")),
                Box::new(arguments.next().expect("two arguments")),
            )
        }
        _ => unreachable!("only supported value builtins are returned"),
    };
    Ok(expression)
}

fn parse_function_argument_builtin_call(input: &str) -> Result<Option<Expression>, String> {
    let input = input.trim_matches(' ');
    if !is_value_builtin_call_syntax(input) {
        return Ok(None);
    }
    let open = input
        .find('(')
        .expect("builtin call syntax has opening parenthesis");
    let name = input[..open].trim_matches(' ').to_owned();
    let Some(arguments) = strip_outer_parentheses(&input[open..])? else {
        return Ok(None);
    };
    let arguments = if arguments.trim_matches(' ').is_empty() {
        Vec::new()
    } else {
        split_expression_terms(arguments, ',')?
            .unwrap_or_else(|| vec![arguments])
            .into_iter()
            .map(parse_function_argument_expression)
            .collect::<Result<Vec<_>, _>>()?
    };
    Ok(Some(build_value_builtin_expression(name, arguments)?))
}

pub(crate) fn is_value_builtin_call_syntax(input: &str) -> bool {
    let Some(open) = input.find('(') else {
        return false;
    };
    let name = input[..open].trim_matches(' ');
    input.ends_with(')')
        && is_identifier(name)
        && matches!(
            name,
            "length"
                | "trim"
                | "toString"
                | "normalizeNFC"
                | "replace"
                | "substring"
                | "containsText"
                | "startsWith"
                | "endsWith"
                | "findText"
                | "findTextLast"
                | "split"
                | "join"
                | "copyList"
                | "pop"
                | "shift"
                | "removeAt"
                | "find"
                | "findLast"
                | "contains"
                | "toUpper"
                | "toLower"
                | "toNumber"
                | "canConvertToNumber"
        )
}

fn parse_function_argument_expression(input: &str) -> Result<Expression, String> {
    let mut expression = input.trim_matches(' ');
    while let Some(inner) = strip_outer_parentheses(expression)? {
        expression = inner.trim_matches(' ');
    }
    if let Some(terms) = split_expression_terms(expression, '+')? {
        let terms = terms
            .into_iter()
            .map(|term| {
                if let Some(expression) = parse_function_argument_builtin_call(term)? {
                    return Ok(expression);
                }
                if let Some((name, arguments)) = parse_direct_function_call(term)? {
                    return Ok(Expression::FunctionCall(name, arguments));
                }
                parse_function_argument_expression_fallback(term)
            })
            .collect::<Result<Vec<_>, String>>()?;
        return Ok(Expression::Add(terms));
    }
    if let Some(expression) = parse_function_argument_builtin_call(expression)? {
        return Ok(expression);
    }
    if let Some((name, arguments)) = parse_direct_function_call(expression)? {
        return Ok(Expression::FunctionCall(name, arguments));
    }
    parse_function_argument_expression_fallback(expression)
}

fn parse_function_argument_expression_fallback(input: &str) -> Result<Expression, String> {
    parse_experimental_expression(input)
}

fn parse_list_literal(input: &str) -> Result<Option<Expression>, String> {
    let input = input.trim_matches(' ');
    if !input.starts_with('[') {
        return Ok(None);
    }
    let mut brackets = 0;
    let mut in_string = false;
    let mut escaped = false;
    for (index, ch) in input.char_indices() {
        if in_string {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                in_string = false;
            }
            continue;
        }
        match ch {
            '"' => in_string = true,
            '[' => {
                brackets += 1;
                if brackets > MAX_EXPRESSION_NESTING_DEPTH {
                    return Err("expression nesting exceeds 256".into());
                }
            }
            ']' => {
                if brackets == 0 {
                    return Ok(None);
                }
                brackets -= 1;
                if brackets == 0 {
                    if index + ch.len_utf8() != input.len() {
                        return Ok(None);
                    }
                    let contents = input[1..index].trim_matches(' ');
                    let expressions = if contents.is_empty() {
                        Vec::new()
                    } else {
                        let terms = split_expression_terms(contents, ',')?
                            .unwrap_or_else(|| vec![contents]);
                        if terms.iter().any(|term| term.trim_matches(' ').is_empty()) {
                            return Err("list literal elements cannot be empty".into());
                        }
                        terms
                            .into_iter()
                            .map(parse_function_argument_expression)
                            .collect::<Result<Vec<_>, _>>()?
                    };
                    return Ok(Some(Expression::List(expressions)));
                }
            }
            _ => {}
        }
    }
    Ok(None)
}

fn parse_call_parts(input: &str) -> Result<Option<(String, Vec<Expression>)>, String> {
    let Some(open) = input.find('(') else {
        return Ok(None);
    };
    let name = input[..open].trim_matches(' ');
    if !is_identifier(name) || !input.ends_with(')') {
        return Ok(None);
    }
    let Some(arguments) = strip_outer_parentheses(&input[open..])? else {
        return Ok(None);
    };
    let mut parsed = Vec::new();
    if !arguments.trim_matches(' ').is_empty() {
        let arguments = split_expression_terms(arguments, ',')?.unwrap_or_else(|| vec![arguments]);
        for argument in arguments {
            parsed.push(parse_function_argument_expression(argument)?);
        }
    }
    Ok(Some((name.to_owned(), parsed)))
}

fn parse_direct_function_call(input: &str) -> Result<Option<(String, Vec<Expression>)>, String> {
    let mut expression = input.trim_matches(' ');
    while let Some(inner) = strip_outer_parentheses(expression)? {
        expression = inner.trim_matches(' ');
    }
    parse_function_call(expression)
}

fn parse_instruction(input: &str) -> Result<(Instruction, &str), String> {
    parse_instruction_with_functions(input, false)
}

#[derive(Debug)]
struct InstructionParseError {
    message: String,
    source_byte_offset: Option<usize>,
}

impl InstructionParseError {
    fn at(message: impl Into<String>, source_byte_offset: usize) -> Self {
        Self {
            message: message.into(),
            source_byte_offset: Some(source_byte_offset),
        }
    }

    fn shifted(mut self, offset: usize) -> Self {
        self.source_byte_offset = self.source_byte_offset.map(|position| position + offset);
        self
    }
}

impl From<&str> for InstructionParseError {
    fn from(message: &str) -> Self {
        Self {
            message: message.into(),
            source_byte_offset: None,
        }
    }
}

impl From<String> for InstructionParseError {
    fn from(message: String) -> Self {
        Self {
            message,
            source_byte_offset: None,
        }
    }
}

fn parse_instruction_with_functions(
    input: &str,
    experimental_functions: bool,
) -> Result<(Instruction, &str), String> {
    parse_instruction_with_source_offset(input, experimental_functions)
        .map_err(|error| error.message)
}

fn parse_instruction_with_source_offset(
    input: &str,
    experimental_functions: bool,
) -> Result<(Instruction, &str), InstructionParseError> {
    if let Some(after_open) = input.strip_prefix('[') {
        let body = after_open.trim_start_matches(' ');
        if let Some(args) = body.strip_prefix("chirp(") {
            if let Some(literal) = args.trim_start_matches(' ').strip_prefix('"') {
                let literal_start = input.len() - literal.len();
                let (text, after_string) =
                    parse_string(literal).map_err(|error| error.shifted(literal_start))?;
                if let Some(remainder) = after_string
                    .trim_start_matches(' ')
                    .strip_prefix(')')
                    .and_then(|s| s.trim_start_matches(' ').strip_prefix(']'))
                {
                    return Ok((Instruction::ChirpText(text), remainder));
                }
            }
        }
    }
    let end = map::box_end(input).ok_or("missing closing ]")?;
    let body = &input[1..end];
    let remainder = &input[end + 1..];
    let body = body.trim_matches(' ');
    if body == "else" {
        return Ok((Instruction::Else, remainder));
    }
    if body == "break" {
        return Ok((Instruction::Break, remainder));
    }
    if body == "continue" {
        return Ok((Instruction::Continue, remainder));
    }
    if let Some(value) = body
        .strip_prefix("chirp(")
        .and_then(|s| s.strip_suffix(')'))
    {
        if experimental_functions {
            let value = value.trim_matches(' ');
            if let Ok(expression) = parse_experimental_expression(value) {
                return Ok((Instruction::ChirpValue(expression), remainder));
            }
            if let Ok(Some((function, arguments))) = parse_function_call(value) {
                return Ok((Instruction::ChirpCall(function, arguments), remainder));
            }
            if let Ok(expression) = parse_function_argument_expression(value) {
                if expression_contains_function_call(&expression) {
                    return Ok((Instruction::ChirpValue(expression), remainder));
                }
            }
            if let Ok(condition) = parse_condition(value, true) {
                return Ok((Instruction::ChirpCondition(condition), remainder));
            }
        }
        let value = if experimental_functions {
            parse_experimental_expression(value)?
        } else {
            Expression::Value(parse_value(value.trim_matches(' '))?)
        };
        return Ok((Instruction::ChirpValue(value), remainder));
    }
    if experimental_functions {
        if let Some((destination, shared)) = parse_eat_instruction(body)? {
            if is_reserved_function_name(&destination) {
                return Err(format!("input destination is reserved: {destination}").into());
            }
            return Ok((Instruction::Eat(destination, shared), remainder));
        }
        if let Some((name, arguments)) = parse_call_parts(body)? {
            if name == "push" {
                if arguments.len() != 2 {
                    return Err("push expects exactly 2 arguments".into());
                }
                let mut arguments = arguments.into_iter();
                return Ok((
                    Instruction::Evaluate(Expression::Push(
                        Box::new(arguments.next().expect("two arguments")),
                        Box::new(arguments.next().expect("two arguments")),
                    )),
                    remainder,
                ));
            }
            if name == "unshift" {
                if arguments.len() != 2 {
                    return Err("unshift expects exactly 2 arguments".into());
                }
                let mut arguments = arguments.into_iter();
                return Ok((
                    Instruction::Evaluate(Expression::Unshift(
                        Box::new(arguments.next().expect("two arguments")),
                        Box::new(arguments.next().expect("two arguments")),
                    )),
                    remainder,
                ));
            }
            if name == "removeValue" {
                if arguments.len() != 2 {
                    return Err("removeValue expects exactly 2 arguments".into());
                }
                let mut arguments = arguments.into_iter();
                return Ok((
                    Instruction::Evaluate(Expression::RemoveValue(
                        Box::new(arguments.next().expect("two arguments")),
                        Box::new(arguments.next().expect("two arguments")),
                    )),
                    remainder,
                ));
            }
            if name == "reverse" {
                if arguments.len() != 1 {
                    return Err("reverse expects exactly 1 argument".into());
                }
                return Ok((
                    Instruction::Evaluate(Expression::Reverse(Box::new(
                        arguments.into_iter().next().expect("one argument"),
                    ))),
                    remainder,
                ));
            }
            if name == "clear" {
                if arguments.len() != 1 {
                    return Err("clear expects exactly 1 argument".into());
                }
                return Ok((
                    Instruction::Evaluate(Expression::Clear(Box::new(
                        arguments.into_iter().next().expect("one argument"),
                    ))),
                    remainder,
                ));
            }
            if name == "insert" {
                if arguments.len() != 3 {
                    return Err("insert expects exactly 3 arguments".into());
                }
                let mut arguments = arguments.into_iter();
                return Ok((
                    Instruction::Evaluate(Expression::Insert(
                        Box::new(arguments.next().expect("three arguments")),
                        Box::new(arguments.next().expect("three arguments")),
                        Box::new(arguments.next().expect("three arguments")),
                    )),
                    remainder,
                ));
            }
            if matches!(name.as_str(), "sort" | "sortDescending") {
                if arguments.len() != 1 {
                    return Err(format!("{name} expects exactly 1 argument").into());
                }
                let argument = Box::new(arguments.into_iter().next().expect("one argument"));
                let expression = if name == "sort" {
                    Expression::Sort(argument)
                } else {
                    Expression::SortDescending(argument)
                };
                return Ok((Instruction::Evaluate(expression), remainder));
            }
        }
        if let Ok(Some((function, arguments))) = parse_function_call(body) {
            return Ok((Instruction::Call(function, arguments), remainder));
        }
        if let Ok(expression) = parse_function_argument_expression(body) {
            if expression_contains_function_call(&expression) {
                return Ok((Instruction::Evaluate(expression), remainder));
            }
        }
        if let Some(expression) = parse_value_builtin_call(body)? {
            return Ok((Instruction::Evaluate(expression), remainder));
        }
    }
    if experimental_functions
        && let Some((target, expression)) = body.split_once('=')
        && let Some((base, index)) = parse_index_parts(target)
    {
        let base = parse_function_argument_expression(base)?;
        let index = parse_function_argument_expression(index)?;
        let expression = parse_function_argument_expression(expression)?;
        return Ok((
            Instruction::Evaluate(Expression::SetIndex(
                Box::new(base),
                Box::new(index),
                Box::new(expression),
            )),
            remainder,
        ));
    }
    let (name, value, shared, local) =
        assignment_parts_with_scope(body).ok_or("unsupported instruction")?;
    if experimental_functions {
        if let Ok(Some((function, arguments))) = parse_function_call(value) {
            return Ok((
                Instruction::CallAssign(name.into(), function, arguments, shared, local),
                remainder,
            ));
        }
        if let Ok(condition) = parse_condition(value, true) {
            if !matches!(condition, Condition::BooleanVariable(_)) {
                return Ok((
                    Instruction::AssignCondition(name.into(), condition, shared, local),
                    remainder,
                ));
            }
        }
        if let Ok(expression) = parse_function_argument_expression(value) {
            if expression_contains_function_call(&expression) {
                return Ok((
                    Instruction::Assign(name.into(), expression, shared, local),
                    remainder,
                ));
            }
        }
    }
    let expression = if experimental_functions {
        parse_experimental_expression(value)?
    } else {
        parse_expression(value)?
    };
    Ok((
        Instruction::Assign(name.into(), expression, shared, local),
        remainder,
    ))
}

fn parse_string(rest: &str) -> Result<(String, &str), InstructionParseError> {
    let mut text = String::new();
    let mut chars = rest.char_indices();
    let after_string = loop {
        match chars.next() {
            Some((index, '"')) => break &rest[index + 1..],
            Some((index, '\\')) => {
                let Some((_, escaped)) = chars.next() else {
                    return Err(InstructionParseError::at("incomplete string escape", index));
                };
                text.push(match escaped {
                    '"' => '"',
                    '\\' => '\\',
                    'n' => '\n',
                    't' => '\t',
                    'u' => {
                        if chars.next().map(|(_, ch)| ch) != Some('{') {
                            return Err(InstructionParseError::at("invalid Unicode escape", index));
                        }
                        let mut scalar = 0u32;
                        let mut digits = 0;
                        loop {
                            match chars.next() {
                                Some((_, '}')) if digits > 0 => break,
                                Some((_, ch)) if ch.is_ascii_hexdigit() && digits < 6 => {
                                    scalar = scalar * 16
                                        + ch.to_digit(16).ok_or_else(|| {
                                            InstructionParseError::at(
                                                "invalid Unicode escape",
                                                index,
                                            )
                                        })?;
                                    digits += 1;
                                }
                                _ => {
                                    return Err(InstructionParseError::at(
                                        "invalid Unicode escape",
                                        index,
                                    ));
                                }
                            }
                        }
                        char::from_u32(scalar).ok_or_else(|| {
                            InstructionParseError::at("Unicode escape is not a scalar value", index)
                        })?
                    }
                    _ => {
                        return Err(InstructionParseError::at(
                            format!("unsupported string escape: \\{escaped}"),
                            index,
                        ));
                    }
                });
            }
            Some((_, ch)) => text.push(ch),
            None => return Err("unterminated string".into()),
        }
    };
    Ok((text, after_string))
}

#[derive(Debug)]
enum ValueError {
    Undefined(String),
    UndefinedShared(String),
    NonNumeric,
    IncompatibleAddition,
    LengthRequiresString,
    SplitRequiresStrings,
    JoinRequiresStringList,
    JoinSeparatorRequiresString,
    CopyListRequiresList,
    PopRequiresList,
    PopRequiresNonEmptyList,
    ShiftRequiresList,
    ShiftRequiresNonEmptyList,
    RemoveValueRequiresList,
    RemoveValueNotFound,
    ReverseRequiresList,
    ClearRequiresList,
    PushRequiresList,
    UnshiftRequiresList,
    InsertRequiresList,
    RemoveAtRequiresList,
    SortRequiresList(&'static str),
    SortRequiresSupportedValues(&'static str),
    FindRequiresList,
    FindLastRequiresList,
    ContainsRequiresList,
    IndexRequiresStringOrList,
    IndexAssignmentRequiresList,
    IndexRequiresInteger,
    IndexOutOfRange,
    StringIndexRequiresInteger,
    StringIndexOutOfRange,
    CaseConversionRequiresString(&'static str),
    TrimRequiresString,
    NormalizeNfcRequiresString,
    FunctionCallDepthExceeded,
    ReplaceRequiresStrings,
    ReplaceOldMustNotBeEmpty,
    SubstringRequiresString,
    SubstringStartRequiresInteger,
    SubstringEndRequiresInteger,
    SubstringStartMustBeNonnegative,
    SubstringEndMustBeNonnegative,
    SliceRequiresStringOrList,
    SliceStartRequiresInteger,
    SliceEndRequiresInteger,
    SliceStartMustBeNonnegative,
    SliceEndMustBeNonnegative,
    TextBuiltinRequiresStrings(&'static str),
    ToNumberRequiresSupportedValue,
    NotBoolean(String),
    IncompatibleComparison,
    Execution(u8, String),
}

fn resolve_value<'a>(
    value: &'a Value,
    variables: &'a HashMap<String, RuntimeValue>,
    globals: &'a HashMap<String, RuntimeValue>,
) -> Result<RuntimeValue, ValueError> {
    match value {
        Value::Integer(number) => Ok(RuntimeValue::Integer(number.clone())),
        Value::String(value) => Ok(RuntimeValue::String(value.clone())),
        Value::Variable(name) => variables
            .get(name)
            .cloned()
            .ok_or_else(|| ValueError::Undefined(name.clone())),
        Value::Shared(name) => globals
            .get(name)
            .cloned()
            .ok_or_else(|| ValueError::UndefinedShared(name.clone())),
        Value::Boolean(value) => Ok(RuntimeValue::Boolean(*value)),
    }
}

fn add_decimal(left: &str, right: &str) -> String {
    let mut left = left.bytes().rev();
    let mut right = right.bytes().rev();
    let mut digits = Vec::new();
    let mut carry = 0u8;
    loop {
        let a = left.next();
        let b = right.next();
        if a.is_none() && b.is_none() && carry == 0 {
            break;
        }
        let sum = a.map_or(0, |digit| digit - b'0') + b.map_or(0, |digit| digit - b'0') + carry;
        digits.push(sum % 10);
        carry = sum / 10;
    }
    digits.reverse();
    if digits.len() > 34 {
        let round_up = digits[34] > 5
            || (digits[34] == 5
                && (digits[35..].iter().any(|&digit| digit != 0) || digits[33] % 2 == 1));
        for digit in &mut digits[34..] {
            *digit = 0;
        }
        if round_up {
            let mut index = 34;
            loop {
                if index == 0 {
                    digits.insert(0, 1);
                    break;
                }
                index -= 1;
                if digits[index] < 9 {
                    digits[index] += 1;
                    break;
                }
                digits[index] = 0;
            }
        }
    }
    digits
        .into_iter()
        .map(|digit| char::from(b'0' + digit))
        .collect()
}

fn parse_integer_text(value: &str) -> Option<String> {
    let (negative, digits) = if let Some(digits) = value.strip_prefix('-') {
        (true, digits)
    } else if let Some(digits) = value.strip_prefix('+') {
        (false, digits)
    } else {
        (false, value)
    };
    if digits.is_empty()
        || !digits.bytes().all(|digit| digit.is_ascii_digit())
        || (digits.len() > 1 && digits.starts_with('0'))
        || digits.len() > MAX_INTEGER_SIGNIFICANT_DIGITS
    {
        return None;
    }
    if digits == "0" {
        Some("0".to_owned())
    } else if negative {
        Some(format!("-{digits}"))
    } else {
        Some(digits.to_owned())
    }
}

fn can_convert_to_number(value: &RuntimeValue) -> bool {
    match value {
        RuntimeValue::Integer(_) => true,
        RuntimeValue::String(value) => parse_integer_text(value).is_some(),
        RuntimeValue::Void | RuntimeValue::Boolean(_) | RuntimeValue::List(_) => false,
    }
}

fn compare_unsigned_decimal(left: &str, right: &str) -> std::cmp::Ordering {
    left.len().cmp(&right.len()).then_with(|| left.cmp(right))
}

fn compare_signed_decimal(left: &str, right: &str) -> std::cmp::Ordering {
    let (left_negative, left_magnitude) = left
        .strip_prefix('-')
        .map_or((false, left), |magnitude| (true, magnitude));
    let (right_negative, right_magnitude) = right
        .strip_prefix('-')
        .map_or((false, right), |magnitude| (true, magnitude));
    match (left_negative, right_negative) {
        (true, false) => std::cmp::Ordering::Less,
        (false, true) => std::cmp::Ordering::Greater,
        (false, false) => compare_unsigned_decimal(left_magnitude, right_magnitude),
        (true, true) => compare_unsigned_decimal(right_magnitude, left_magnitude),
    }
}

fn subtract_decimal(larger: &str, smaller: &str) -> String {
    let mut larger = larger.bytes().rev();
    let mut smaller = smaller.bytes().rev();
    let mut digits = Vec::new();
    let mut borrow = 0i8;
    while let Some(digit) = larger.next() {
        let mut difference = (digit - b'0') as i8 - borrow;
        if let Some(smaller_digit) = smaller.next() {
            difference -= (smaller_digit - b'0') as i8;
        }
        if difference < 0 {
            difference += 10;
            borrow = 1;
        } else {
            borrow = 0;
        }
        digits.push(difference as u8);
    }
    while digits.len() > 1 && digits.last() == Some(&0) {
        digits.pop();
    }
    digits.reverse();
    digits
        .into_iter()
        .map(|digit| char::from(b'0' + digit))
        .collect()
}

fn add_signed_decimal(left: &str, right: &str) -> String {
    let (left_negative, left_magnitude) = left
        .strip_prefix('-')
        .map_or((false, left), |magnitude| (true, magnitude));
    let (right_negative, right_magnitude) = right
        .strip_prefix('-')
        .map_or((false, right), |magnitude| (true, magnitude));
    if left_negative == right_negative {
        let magnitude = add_decimal(left_magnitude, right_magnitude);
        if left_negative && magnitude != "0" {
            format!("-{magnitude}")
        } else {
            magnitude
        }
    } else {
        match compare_unsigned_decimal(left_magnitude, right_magnitude) {
            std::cmp::Ordering::Equal => "0".to_owned(),
            std::cmp::Ordering::Greater => {
                let magnitude = subtract_decimal(left_magnitude, right_magnitude);
                if left_negative {
                    format!("-{magnitude}")
                } else {
                    magnitude
                }
            }
            std::cmp::Ordering::Less => {
                let magnitude = subtract_decimal(right_magnitude, left_magnitude);
                if right_negative {
                    format!("-{magnitude}")
                } else {
                    magnitude
                }
            }
        }
    }
}

fn evaluate_function_condition_assignment(
    target: &str,
    shared: bool,
    local_initialization: bool,
    condition: &Condition,
    program: &map::Program,
    variables: &HashMap<String, RuntimeValue>,
    globals: &mut HashMap<String, RuntimeValue>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    input: &mut ProgramInput<'_>,
    camera: &mut Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<bool, ValueError> {
    let shared_scope =
        assignment_variables(target, shared, local_initialization, variables, globals);
    let assignment_scope = shared_scope.as_ref().unwrap_or(variables);
    evaluate_condition_with_functions(
        condition,
        program,
        assignment_scope,
        globals,
        caffeine,
        stdout,
        input,
        camera,
        path,
        no_source_context,
        depth,
    )
}

fn evaluate_expression_with_globals(
    expression: &Expression,
    variables: &HashMap<String, RuntimeValue>,
    globals: &HashMap<String, RuntimeValue>,
) -> Result<RuntimeValue, ValueError> {
    match expression {
        Expression::Value(value) => resolve_value(value, variables, globals),
        Expression::FunctionCall(name, _) => Err(ValueError::Execution(
            2,
            format!("function call argument {name}() requires an execution context"),
        )),
        Expression::List(expressions) => expressions
            .iter()
            .map(|expression| evaluate_expression_with_globals(expression, variables, globals))
            .collect::<Result<Vec<_>, _>>()
            .map(|values| RuntimeValue::List(Rc::new(RefCell::new(values)))),
        Expression::Index(list, index) => {
            let list = evaluate_expression_with_globals(list, variables, globals)?;
            let index = evaluate_expression_with_globals(index, variables, globals)?;
            read_indexed_value(list, index)
        }
        Expression::Slice(value, start, end) => {
            let value = evaluate_expression_with_globals(value, variables, globals)?;
            let start = start
                .as_deref()
                .map(|start| evaluate_expression_with_globals(start, variables, globals))
                .transpose()?;
            let end = end
                .as_deref()
                .map(|end| evaluate_expression_with_globals(end, variables, globals))
                .transpose()?;
            slice_runtime_value(value, start, end)
        }
        Expression::SetIndex(list, index, value) => {
            write_list_index(
                evaluate_expression_with_globals(list, variables, globals)?,
                evaluate_expression_with_globals(index, variables, globals)?,
                evaluate_expression_with_globals(value, variables, globals)?,
            )?;
            Ok(RuntimeValue::Void)
        }
        Expression::RemoveValue(list, value) => {
            let list = list_reference(
                evaluate_expression_with_globals(list, variables, globals)?,
                ValueError::RemoveValueRequiresList,
            )?;
            remove_list_value(
                list,
                evaluate_expression_with_globals(value, variables, globals)?,
            )?;
            Ok(RuntimeValue::Void)
        }
        Expression::Reverse(list) => {
            reverse_list(evaluate_expression_with_globals(list, variables, globals)?)?;
            Ok(RuntimeValue::Void)
        }
        Expression::Clear(list) => {
            clear_list(evaluate_expression_with_globals(list, variables, globals)?)?;
            Ok(RuntimeValue::Void)
        }
        Expression::Unshift(list, value) => {
            unshift_list_value(
                evaluate_expression_with_globals(list, variables, globals)?,
                evaluate_expression_with_globals(value, variables, globals)?,
            )?;
            Ok(RuntimeValue::Void)
        }
        Expression::Push(list, value) => {
            push_list_value(
                evaluate_expression_with_globals(list, variables, globals)?,
                evaluate_expression_with_globals(value, variables, globals)?,
            )?;
            Ok(RuntimeValue::Void)
        }
        Expression::Insert(list, index, value) => {
            let list = list_reference(
                evaluate_expression_with_globals(list, variables, globals)?,
                ValueError::InsertRequiresList,
            )?;
            let index = list_insertion_index(
                &list,
                evaluate_expression_with_globals(index, variables, globals)?,
            )?;
            let value = evaluate_expression_with_globals(value, variables, globals)?;
            list.borrow_mut().insert(index, value);
            Ok(RuntimeValue::Void)
        }
        Expression::Sort(list) => {
            sort_list(
                evaluate_expression_with_globals(list, variables, globals)?,
                false,
            )?;
            Ok(RuntimeValue::Void)
        }
        Expression::SortDescending(list) => {
            sort_list(
                evaluate_expression_with_globals(list, variables, globals)?,
                true,
            )?;
            Ok(RuntimeValue::Void)
        }
        Expression::CopyList(list) => {
            let list = list_reference(
                evaluate_expression_with_globals(list, variables, globals)?,
                ValueError::CopyListRequiresList,
            )?;
            Ok(RuntimeValue::List(Rc::new(RefCell::new(
                list.borrow().clone(),
            ))))
        }
        Expression::Pop(list) => {
            let list = list_reference(
                evaluate_expression_with_globals(list, variables, globals)?,
                ValueError::PopRequiresList,
            )?;
            let value = list
                .borrow_mut()
                .pop()
                .ok_or(ValueError::PopRequiresNonEmptyList)?;
            Ok(value)
        }
        Expression::Shift(list) => {
            shift_list_value(evaluate_expression_with_globals(list, variables, globals)?)
        }
        Expression::RemoveAt(list, index) => {
            let list = list_reference(
                evaluate_expression_with_globals(list, variables, globals)?,
                ValueError::RemoveAtRequiresList,
            )?;
            remove_list_index(
                list,
                evaluate_expression_with_globals(index, variables, globals)?,
            )
        }
        Expression::Find(list, target) => {
            let list = list_reference(
                evaluate_expression_with_globals(list, variables, globals)?,
                ValueError::FindRequiresList,
            )?;
            let target = evaluate_expression_with_globals(target, variables, globals)?;
            Ok(RuntimeValue::Integer(
                find_list_index(list, target, false)
                    .map_or_else(|| "-1".to_owned(), |index| index.to_string()),
            ))
        }
        Expression::FindLast(list, target) => {
            let list = list_reference(
                evaluate_expression_with_globals(list, variables, globals)?,
                ValueError::FindLastRequiresList,
            )?;
            let target = evaluate_expression_with_globals(target, variables, globals)?;
            Ok(RuntimeValue::Integer(
                find_list_index(list, target, true)
                    .map_or_else(|| "-1".to_owned(), |index| index.to_string()),
            ))
        }
        Expression::Contains(list, target) => {
            let list = list_reference(
                evaluate_expression_with_globals(list, variables, globals)?,
                ValueError::ContainsRequiresList,
            )?;
            let target = evaluate_expression_with_globals(target, variables, globals)?;
            Ok(RuntimeValue::Boolean(
                find_list_index(list, target, false).is_some(),
            ))
        }
        Expression::Length(value) => {
            let value = evaluate_expression_with_globals(value, variables, globals)?;
            match value {
                RuntimeValue::String(value) => {
                    Ok(RuntimeValue::Integer(value.chars().count().to_string()))
                }
                RuntimeValue::List(values) => {
                    Ok(RuntimeValue::Integer(values.borrow().len().to_string()))
                }
                _ => Err(ValueError::LengthRequiresString),
            }
        }
        Expression::Split(text, separator) => {
            let text = match evaluate_expression_with_globals(text, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::SplitRequiresStrings),
            };
            let separator = match evaluate_expression_with_globals(separator, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::SplitRequiresStrings),
            };
            let values: Vec<String> = if separator.is_empty() {
                text.chars()
                    .map(|character| character.to_string())
                    .collect()
            } else {
                text.split(&separator).map(str::to_owned).collect()
            };
            Ok(RuntimeValue::List(Rc::new(RefCell::new(
                values.into_iter().map(RuntimeValue::String).collect(),
            ))))
        }
        Expression::Join(items, separator) => {
            let items = list_reference(
                evaluate_expression_with_globals(items, variables, globals)?,
                ValueError::JoinRequiresStringList,
            )?;
            let separator = match evaluate_expression_with_globals(separator, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::JoinSeparatorRequiresString),
            };
            let items = items.borrow();
            let mut strings = Vec::with_capacity(items.len());
            for value in items.iter() {
                let RuntimeValue::String(value) = value else {
                    return Err(ValueError::JoinRequiresStringList);
                };
                strings.push(value.as_str());
            }
            Ok(RuntimeValue::String(strings.join(&separator)))
        }
        Expression::ToUpper(value) => {
            match evaluate_expression_with_globals(value, variables, globals)? {
                RuntimeValue::String(value) => Ok(RuntimeValue::String(
                    CaseMapper::new()
                        .uppercase_to_string(&value, &icu_locale_core::langid!("und"))
                        .into_owned(),
                )),
                _ => Err(ValueError::CaseConversionRequiresString("toUpper")),
            }
        }
        Expression::ToLower(value) => {
            match evaluate_expression_with_globals(value, variables, globals)? {
                RuntimeValue::String(value) => Ok(RuntimeValue::String(
                    CaseMapper::new()
                        .lowercase_to_string(&value, &icu_locale_core::langid!("und"))
                        .into_owned(),
                )),
                _ => Err(ValueError::CaseConversionRequiresString("toLower")),
            }
        }
        Expression::Trim(value) => {
            let value = evaluate_expression_with_globals(value, variables, globals)?;
            match value {
                RuntimeValue::String(value) => {
                    Ok(RuntimeValue::String(trim_unicode_white_space(&value)))
                }
                _ => Err(ValueError::TrimRequiresString),
            }
        }
        Expression::NormalizeNfc(value) => {
            let value = evaluate_expression_with_globals(value, variables, globals)?;
            match value {
                RuntimeValue::String(value) => Ok(RuntimeValue::String(
                    ComposingNormalizerBorrowed::new_nfc()
                        .normalize(&value)
                        .into_owned(),
                )),
                _ => Err(ValueError::NormalizeNfcRequiresString),
            }
        }
        Expression::ToString(value) => {
            let value = evaluate_expression_with_globals(value, variables, globals)?;
            Ok(RuntimeValue::String(to_string_runtime_value(&value)))
        }
        Expression::ToNumber(value) => {
            let value = evaluate_expression_with_globals(value, variables, globals)?;
            match value {
                RuntimeValue::Integer(value) => Ok(RuntimeValue::Integer(value)),
                RuntimeValue::String(value) => parse_integer_text(&value)
                    .map(RuntimeValue::Integer)
                    .ok_or(ValueError::ToNumberRequiresSupportedValue),
                RuntimeValue::Void | RuntimeValue::Boolean(_) | RuntimeValue::List(_) => {
                    Err(ValueError::ToNumberRequiresSupportedValue)
                }
            }
        }
        Expression::CanConvertToNumber(value) => {
            let value = evaluate_expression_with_globals(value, variables, globals)?;
            Ok(RuntimeValue::Boolean(can_convert_to_number(&value)))
        }
        Expression::Replace(text, old, replacement) => {
            let text = match evaluate_expression_with_globals(text, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::ReplaceRequiresStrings),
            };
            let old = match evaluate_expression_with_globals(old, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::ReplaceRequiresStrings),
            };
            if old.is_empty() {
                return Err(ValueError::ReplaceOldMustNotBeEmpty);
            }
            let replacement =
                match evaluate_expression_with_globals(replacement, variables, globals)? {
                    RuntimeValue::String(value) => value,
                    _ => return Err(ValueError::ReplaceRequiresStrings),
                };
            Ok(RuntimeValue::String(text.replace(&old, &replacement)))
        }
        Expression::Substring(text, start, end) => {
            let text = match evaluate_expression_with_globals(text, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::SubstringRequiresString),
            };
            let start = substring_index(
                evaluate_expression_with_globals(start, variables, globals)?,
                true,
            )?;
            let end = substring_index(
                evaluate_expression_with_globals(end, variables, globals)?,
                false,
            )?;
            let length = text.chars().count();
            let start = start.min(length);
            let end = end.min(length);
            let result = text
                .chars()
                .skip(start)
                .take(end.saturating_sub(start))
                .collect();
            Ok(RuntimeValue::String(result))
        }
        Expression::TextPredicate(predicate, text, part) => {
            let text = match evaluate_expression_with_globals(text, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::TextBuiltinRequiresStrings(predicate.name())),
            };
            let part = match evaluate_expression_with_globals(part, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::TextBuiltinRequiresStrings(predicate.name())),
            };
            let matches = match predicate {
                TextPredicate::Contains => text.contains(&part),
                TextPredicate::StartsWith => text.starts_with(&part),
                TextPredicate::EndsWith => text.ends_with(&part),
            };
            Ok(RuntimeValue::Boolean(matches))
        }
        Expression::TextSearch(search, text, part) => {
            let text = match evaluate_expression_with_globals(text, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::TextBuiltinRequiresStrings(search.name())),
            };
            let part = match evaluate_expression_with_globals(part, variables, globals)? {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::TextBuiltinRequiresStrings(search.name())),
            };
            let byte_index = match search {
                TextSearch::First => text.find(&part),
                TextSearch::Last => text.rfind(&part),
            };
            let index = byte_index
                .map(|byte_index| text[..byte_index].chars().count().to_string())
                .unwrap_or_else(|| "-1".to_owned());
            Ok(RuntimeValue::Integer(index))
        }
        Expression::Add(expressions) => {
            let mut expressions = expressions.iter();
            let mut total = evaluate_expression_with_globals(
                expressions
                    .next()
                    .expect("addition has at least two operands"),
                variables,
                globals,
            )?;
            for expression in expressions {
                let next = evaluate_expression_with_globals(expression, variables, globals)?;
                total = add_runtime_values(total, next)?;
            }
            Ok(total)
        }
    }
}

fn evaluate_function_arguments(
    expressions: &[Expression],
    program: &map::Program,
    variables: &HashMap<String, RuntimeValue>,
    globals: &mut HashMap<String, RuntimeValue>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    input: &mut ProgramInput<'_>,
    camera: &mut Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<Vec<RuntimeValue>, ValueError> {
    expressions
        .iter()
        .map(|expression| {
            evaluate_function_argument_expression(
                expression,
                program,
                variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )
        })
        .collect()
}

fn evaluate_for_value_with_functions(
    value: &map::ForValue,
    program: &map::Program,
    variables: &HashMap<String, RuntimeValue>,
    globals: &mut HashMap<String, RuntimeValue>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    input: &mut ProgramInput<'_>,
    camera: &mut Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<RuntimeValue, ValueError> {
    match value {
        map::ForValue::Expression(expression) => evaluate_function_argument_expression(
            expression,
            program,
            variables,
            globals,
            caffeine,
            stdout,
            input,
            camera,
            path,
            no_source_context,
            depth,
        ),
        map::ForValue::Condition(condition) => evaluate_condition_with_functions(
            condition,
            program,
            variables,
            globals,
            caffeine,
            stdout,
            input,
            camera,
            path,
            no_source_context,
            depth,
        )
        .map(RuntimeValue::Boolean),
    }
}

fn evaluate_function_argument_expression(
    expression: &Expression,
    program: &map::Program,
    variables: &HashMap<String, RuntimeValue>,
    globals: &mut HashMap<String, RuntimeValue>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    input: &mut ProgramInput<'_>,
    camera: &mut Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<RuntimeValue, ValueError> {
    macro_rules! evaluate_child {
        ($child:expr) => {
            evaluate_function_argument_expression(
                $child,
                program,
                variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )?
        };
    }

    match expression {
        Expression::FunctionCall(name, arguments) => {
            let arguments = evaluate_function_arguments(
                arguments,
                program,
                variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )?;
            if depth >= MAX_FUNCTION_CALL_DEPTH {
                return Err(ValueError::FunctionCallDepthExceeded);
            }
            execute_function(
                program,
                name,
                &arguments,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth + 1,
            )
            .map_err(|(code, message)| ValueError::Execution(code, message))
        }
        Expression::Add(expressions) => {
            let mut expressions = expressions.iter();
            let mut total = evaluate_function_argument_expression(
                expressions
                    .next()
                    .expect("addition has at least two operands"),
                program,
                variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )?;
            for expression in expressions {
                let next = evaluate_function_argument_expression(
                    expression,
                    program,
                    variables,
                    globals,
                    caffeine,
                    stdout,
                    input,
                    camera,
                    path,
                    no_source_context,
                    depth,
                )?;
                total = add_runtime_values(total, next)?;
            }
            Ok(total)
        }
        Expression::List(expressions) => {
            let values = expressions
                .iter()
                .map(|expression| {
                    evaluate_function_argument_expression(
                        expression,
                        program,
                        variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                })
                .collect::<Result<Vec<_>, _>>()?;
            Ok(RuntimeValue::List(Rc::new(RefCell::new(values))))
        }
        Expression::Index(list, index) => {
            let list = evaluate_child!(list);
            let index = evaluate_child!(index);
            read_indexed_value(list, index)
        }
        Expression::Slice(value, start, end) => {
            let value = evaluate_child!(value);
            let start = match start.as_deref() {
                Some(start) => Some(evaluate_child!(start)),
                None => None,
            };
            let end = match end.as_deref() {
                Some(end) => Some(evaluate_child!(end)),
                None => None,
            };
            slice_runtime_value(value, start, end)
        }
        Expression::SetIndex(list, index, value) => {
            write_list_index(
                evaluate_child!(list),
                evaluate_child!(index),
                evaluate_child!(value),
            )?;
            Ok(RuntimeValue::Void)
        }
        Expression::Push(list, value) => {
            push_list_value(evaluate_child!(list), evaluate_child!(value))?;
            Ok(RuntimeValue::Void)
        }
        Expression::Unshift(list, value) => {
            unshift_list_value(evaluate_child!(list), evaluate_child!(value))?;
            Ok(RuntimeValue::Void)
        }
        Expression::RemoveValue(list, value) => {
            let list = list_reference(evaluate_child!(list), ValueError::RemoveValueRequiresList)?;
            remove_list_value(list, evaluate_child!(value))?;
            Ok(RuntimeValue::Void)
        }
        Expression::Reverse(list) => {
            reverse_list(evaluate_child!(list))?;
            Ok(RuntimeValue::Void)
        }
        Expression::Clear(list) => {
            clear_list(evaluate_child!(list))?;
            Ok(RuntimeValue::Void)
        }
        Expression::Insert(list, index, value) => {
            let list = list_reference(evaluate_child!(list), ValueError::InsertRequiresList)?;
            let index = list_insertion_index(&list, evaluate_child!(index))?;
            let value = evaluate_child!(value);
            list.borrow_mut().insert(index, value);
            Ok(RuntimeValue::Void)
        }
        Expression::Sort(list) => {
            sort_list(evaluate_child!(list), false)?;
            Ok(RuntimeValue::Void)
        }
        Expression::SortDescending(list) => {
            sort_list(evaluate_child!(list), true)?;
            Ok(RuntimeValue::Void)
        }
        Expression::CopyList(list) => {
            let list = list_reference(evaluate_child!(list), ValueError::CopyListRequiresList)?;
            Ok(RuntimeValue::List(Rc::new(RefCell::new(
                list.borrow().clone(),
            ))))
        }
        Expression::Pop(list) => {
            let list = list_reference(evaluate_child!(list), ValueError::PopRequiresList)?;
            let value = list
                .borrow_mut()
                .pop()
                .ok_or(ValueError::PopRequiresNonEmptyList)?;
            Ok(value)
        }
        Expression::Shift(list) => shift_list_value(evaluate_child!(list)),
        Expression::RemoveAt(list, index) => {
            let list = list_reference(evaluate_child!(list), ValueError::RemoveAtRequiresList)?;
            remove_list_index(list, evaluate_child!(index))
        }
        Expression::Find(list, target) => {
            let list = list_reference(evaluate_child!(list), ValueError::FindRequiresList)?;
            let target = evaluate_child!(target);
            Ok(RuntimeValue::Integer(
                find_list_index(list, target, false)
                    .map_or_else(|| "-1".to_owned(), |index| index.to_string()),
            ))
        }
        Expression::FindLast(list, target) => {
            let list = list_reference(evaluate_child!(list), ValueError::FindLastRequiresList)?;
            let target = evaluate_child!(target);
            Ok(RuntimeValue::Integer(
                find_list_index(list, target, true)
                    .map_or_else(|| "-1".to_owned(), |index| index.to_string()),
            ))
        }
        Expression::Contains(list, target) => {
            let list = list_reference(evaluate_child!(list), ValueError::ContainsRequiresList)?;
            let target = evaluate_child!(target);
            Ok(RuntimeValue::Boolean(
                find_list_index(list, target, false).is_some(),
            ))
        }
        Expression::Length(value) => match evaluate_child!(value) {
            RuntimeValue::String(value) => {
                Ok(RuntimeValue::Integer(value.chars().count().to_string()))
            }
            RuntimeValue::List(values) => {
                Ok(RuntimeValue::Integer(values.borrow().len().to_string()))
            }
            _ => Err(ValueError::LengthRequiresString),
        },
        Expression::Split(text, separator) => {
            let text = match evaluate_child!(text) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::SplitRequiresStrings),
            };
            let separator = match evaluate_child!(separator) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::SplitRequiresStrings),
            };
            let values: Vec<String> = if separator.is_empty() {
                text.chars()
                    .map(|character| character.to_string())
                    .collect()
            } else {
                text.split(&separator).map(str::to_owned).collect()
            };
            Ok(RuntimeValue::List(Rc::new(RefCell::new(
                values.into_iter().map(RuntimeValue::String).collect(),
            ))))
        }
        Expression::Join(items, separator) => {
            let items = list_reference(evaluate_child!(items), ValueError::JoinRequiresStringList)?;
            let separator = match evaluate_child!(separator) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::JoinSeparatorRequiresString),
            };
            let items = items.borrow();
            let mut strings = Vec::with_capacity(items.len());
            for value in items.iter() {
                let RuntimeValue::String(value) = value else {
                    return Err(ValueError::JoinRequiresStringList);
                };
                strings.push(value.as_str());
            }
            Ok(RuntimeValue::String(strings.join(&separator)))
        }
        Expression::ToUpper(value) => match evaluate_child!(value) {
            RuntimeValue::String(value) => Ok(RuntimeValue::String(
                CaseMapper::new()
                    .uppercase_to_string(&value, &icu_locale_core::langid!("und"))
                    .into_owned(),
            )),
            _ => Err(ValueError::CaseConversionRequiresString("toUpper")),
        },
        Expression::ToLower(value) => match evaluate_child!(value) {
            RuntimeValue::String(value) => Ok(RuntimeValue::String(
                CaseMapper::new()
                    .lowercase_to_string(&value, &icu_locale_core::langid!("und"))
                    .into_owned(),
            )),
            _ => Err(ValueError::CaseConversionRequiresString("toLower")),
        },
        Expression::Trim(value) => match evaluate_child!(value) {
            RuntimeValue::String(value) => {
                Ok(RuntimeValue::String(trim_unicode_white_space(&value)))
            }
            _ => Err(ValueError::TrimRequiresString),
        },
        Expression::NormalizeNfc(value) => match evaluate_child!(value) {
            RuntimeValue::String(value) => Ok(RuntimeValue::String(
                ComposingNormalizerBorrowed::new_nfc()
                    .normalize(&value)
                    .into_owned(),
            )),
            _ => Err(ValueError::NormalizeNfcRequiresString),
        },
        Expression::ToString(value) => {
            let value = evaluate_child!(value);
            Ok(RuntimeValue::String(to_string_runtime_value(&value)))
        }
        Expression::ToNumber(value) => match evaluate_child!(value) {
            RuntimeValue::Integer(value) => Ok(RuntimeValue::Integer(value)),
            RuntimeValue::String(value) => parse_integer_text(&value)
                .map(RuntimeValue::Integer)
                .ok_or(ValueError::ToNumberRequiresSupportedValue),
            RuntimeValue::Void | RuntimeValue::Boolean(_) | RuntimeValue::List(_) => {
                Err(ValueError::ToNumberRequiresSupportedValue)
            }
        },
        Expression::CanConvertToNumber(value) => {
            let value = evaluate_child!(value);
            Ok(RuntimeValue::Boolean(can_convert_to_number(&value)))
        }
        Expression::Replace(text, old, replacement) => {
            let text = match evaluate_child!(text) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::ReplaceRequiresStrings),
            };
            let old = match evaluate_child!(old) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::ReplaceRequiresStrings),
            };
            if old.is_empty() {
                return Err(ValueError::ReplaceOldMustNotBeEmpty);
            }
            let replacement = match evaluate_child!(replacement) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::ReplaceRequiresStrings),
            };
            Ok(RuntimeValue::String(text.replace(&old, &replacement)))
        }
        Expression::Substring(text, start, end) => {
            let text = match evaluate_child!(text) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::SubstringRequiresString),
            };
            let start = substring_index(evaluate_child!(start), true)?;
            let end = substring_index(evaluate_child!(end), false)?;
            let length = text.chars().count();
            let start = start.min(length);
            let end = end.min(length);
            let result = text
                .chars()
                .skip(start)
                .take(end.saturating_sub(start))
                .collect();
            Ok(RuntimeValue::String(result))
        }
        Expression::TextPredicate(predicate, text, part) => {
            let text = match evaluate_child!(text) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::TextBuiltinRequiresStrings(predicate.name())),
            };
            let part = match evaluate_child!(part) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::TextBuiltinRequiresStrings(predicate.name())),
            };
            let matches = match predicate {
                TextPredicate::Contains => text.contains(&part),
                TextPredicate::StartsWith => text.starts_with(&part),
                TextPredicate::EndsWith => text.ends_with(&part),
            };
            Ok(RuntimeValue::Boolean(matches))
        }
        Expression::TextSearch(search, text, part) => {
            let text = match evaluate_child!(text) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::TextBuiltinRequiresStrings(search.name())),
            };
            let part = match evaluate_child!(part) {
                RuntimeValue::String(value) => value,
                _ => return Err(ValueError::TextBuiltinRequiresStrings(search.name())),
            };
            let byte_index = match search {
                TextSearch::First => text.find(&part),
                TextSearch::Last => text.rfind(&part),
            };
            let index = byte_index
                .map(|byte_index| text[..byte_index].chars().count().to_string())
                .unwrap_or_else(|| "-1".to_owned());
            Ok(RuntimeValue::Integer(index))
        }
        _ => evaluate_expression_with_globals(expression, variables, globals),
    }
}

fn add_runtime_values(left: RuntimeValue, right: RuntimeValue) -> Result<RuntimeValue, ValueError> {
    match (left, right) {
        (RuntimeValue::Integer(left), RuntimeValue::Integer(right)) => {
            Ok(RuntimeValue::Integer(add_signed_decimal(&left, &right)))
        }
        (RuntimeValue::String(left), RuntimeValue::String(right)) => {
            Ok(RuntimeValue::String(left + &right))
        }
        (RuntimeValue::Integer(_), RuntimeValue::String(_))
        | (RuntimeValue::String(_), RuntimeValue::Integer(_)) => {
            Err(ValueError::IncompatibleAddition)
        }
        _ => Err(ValueError::NonNumeric),
    }
}

fn resolve_default_value(
    value: &DefaultValue,
    parameters: &HashMap<String, RuntimeValue>,
    globals: &HashMap<String, RuntimeValue>,
) -> Result<RuntimeValue, ValueError> {
    match value {
        DefaultValue::Integer(number) => Ok(RuntimeValue::Integer(number.clone())),
        DefaultValue::String(value) => Ok(RuntimeValue::String(value.clone())),
        DefaultValue::Boolean(value) => Ok(RuntimeValue::Boolean(*value)),
        DefaultValue::Parameter(name) => parameters
            .get(name)
            .or_else(|| globals.get(name))
            .cloned()
            .ok_or_else(|| ValueError::Undefined(name.clone())),
        DefaultValue::Shared(name) => globals
            .get(name)
            .cloned()
            .ok_or_else(|| ValueError::Undefined(name.clone())),
    }
}

fn default_scope(
    parameters: &HashMap<String, RuntimeValue>,
    globals: &HashMap<String, RuntimeValue>,
) -> HashMap<String, RuntimeValue> {
    let mut variables = globals.clone();
    variables.extend(parameters.clone());
    variables
}

fn evaluate_default_expression(
    expression: &DefaultExpression,
    parameters: &HashMap<String, RuntimeValue>,
    program: &map::Program,
    globals: &mut HashMap<String, RuntimeValue>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    input: &mut ProgramInput<'_>,
    camera: &mut Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<RuntimeValue, ValueError> {
    match expression {
        DefaultExpression::Value(value) => resolve_default_value(value, parameters, globals),
        DefaultExpression::Builtin(expression) => {
            let variables = default_scope(parameters, globals);
            evaluate_expression_with_globals(expression, &variables, globals)
        }
        DefaultExpression::FunctionCall(expression) => {
            let variables = default_scope(parameters, globals);
            evaluate_function_argument_expression(
                expression,
                program,
                &variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )
        }
        DefaultExpression::Add(expressions) => {
            let mut expressions = expressions.iter();
            let mut total = evaluate_default_expression(
                expressions
                    .next()
                    .expect("addition has at least two operands"),
                parameters,
                program,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )?;
            for expression in expressions {
                let next = evaluate_default_expression(
                    expression,
                    parameters,
                    program,
                    globals,
                    caffeine,
                    stdout,
                    input,
                    camera,
                    path,
                    no_source_context,
                    depth,
                )?;
                total = add_runtime_values(total, next)?;
            }
            Ok(total)
        }
    }
}

#[cfg(test)]
fn evaluate_condition(
    condition: &Condition,
    variables: &HashMap<String, RuntimeValue>,
) -> Result<bool, ValueError> {
    evaluate_condition_with_globals(condition, variables, variables)
}

fn evaluate_condition_with_globals(
    condition: &Condition,
    variables: &HashMap<String, RuntimeValue>,
    globals: &HashMap<String, RuntimeValue>,
) -> Result<bool, ValueError> {
    match condition {
        Condition::Literal(value) => Ok(*value),
        Condition::BooleanVariable(name) => match variables.get(name) {
            Some(RuntimeValue::Boolean(value)) => Ok(*value),
            Some(_) => Err(ValueError::NotBoolean(name.clone())),
            None => Err(ValueError::Undefined(name.clone())),
        },
        Condition::ValuePredicate(expression) => {
            match evaluate_expression_with_globals(expression, variables, globals)? {
                RuntimeValue::Boolean(value) => Ok(value),
                _ => Err(ValueError::NotBoolean("text predicate".into())),
            }
        }
        Condition::FunctionCall(name, _) => Err(ValueError::Execution(
            2,
            format!("function call condition {name}() requires an execution context"),
        )),
        Condition::CompareWithCalls(_, _) => Err(ValueError::Execution(
            2,
            "function call comparison requires an execution context".into(),
        )),
        Condition::Compare(operands, operators) => {
            let mut operands = operands.iter();
            let mut previous = evaluate_expression_with_globals(
                operands
                    .next()
                    .expect("comparison has at least two operands"),
                variables,
                globals,
            )?;
            for operator in operators {
                let next = evaluate_expression_with_globals(
                    operands
                        .next()
                        .expect("comparison has one more operand than operators"),
                    variables,
                    globals,
                )?;
                let matches = compare_values(&previous, operator, &next)?;
                if !matches {
                    return Ok(false);
                }
                previous = next;
            }
            Ok(true)
        }
        Condition::And(conditions) => {
            for condition in conditions {
                if !evaluate_condition_with_globals(condition, variables, globals)? {
                    return Ok(false);
                }
            }
            Ok(true)
        }
        Condition::Or(conditions) => {
            for condition in conditions {
                if evaluate_condition_with_globals(condition, variables, globals)? {
                    return Ok(true);
                }
            }
            Ok(false)
        }
        Condition::Not(condition) => Ok(!evaluate_condition_with_globals(
            condition, variables, globals,
        )?),
    }
}

fn evaluate_condition_with_functions(
    condition: &Condition,
    program: &map::Program,
    variables: &HashMap<String, RuntimeValue>,
    globals: &mut HashMap<String, RuntimeValue>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    input: &mut ProgramInput<'_>,
    camera: &mut Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<bool, ValueError> {
    match condition {
        Condition::ValuePredicate(expression) => {
            match evaluate_function_argument_expression(
                expression,
                program,
                variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )? {
                RuntimeValue::Boolean(value) => Ok(value),
                _ => Err(ValueError::NotBoolean("text predicate".into())),
            }
        }
        Condition::FunctionCall(name, expressions) => {
            let arguments = evaluate_function_arguments(
                expressions,
                program,
                variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )?;
            if depth >= MAX_FUNCTION_CALL_DEPTH {
                return Err(ValueError::FunctionCallDepthExceeded);
            }
            let value = execute_function(
                program,
                name,
                &arguments,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth + 1,
            )
            .map_err(|(code, message)| ValueError::Execution(code, message))?;
            match value {
                RuntimeValue::Boolean(value) => Ok(value),
                _ => Err(ValueError::NotBoolean(format!("{name}()"))),
            }
        }
        Condition::CompareWithCalls(operands, operators) => {
            let mut operands = operands.iter();
            let mut previous = evaluate_comparison_operand_with_functions(
                operands
                    .next()
                    .expect("comparison has at least two operands"),
                program,
                variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )?;
            for operator in operators {
                let next = evaluate_comparison_operand_with_functions(
                    operands
                        .next()
                        .expect("comparison has one more operand than operators"),
                    program,
                    variables,
                    globals,
                    caffeine,
                    stdout,
                    input,
                    camera,
                    path,
                    no_source_context,
                    depth,
                )?;
                let matches = compare_values(&previous, operator, &next)?;
                if !matches {
                    return Ok(false);
                }
                previous = next;
            }
            Ok(true)
        }
        Condition::And(conditions) => {
            for condition in conditions {
                if !evaluate_condition_with_functions(
                    condition,
                    program,
                    variables,
                    globals,
                    caffeine,
                    stdout,
                    input,
                    camera,
                    path,
                    no_source_context,
                    depth,
                )? {
                    return Ok(false);
                }
            }
            Ok(true)
        }
        Condition::Or(conditions) => {
            for condition in conditions {
                if evaluate_condition_with_functions(
                    condition,
                    program,
                    variables,
                    globals,
                    caffeine,
                    stdout,
                    input,
                    camera,
                    path,
                    no_source_context,
                    depth,
                )? {
                    return Ok(true);
                }
            }
            Ok(false)
        }
        Condition::Not(condition) => Ok(!evaluate_condition_with_functions(
            condition,
            program,
            variables,
            globals,
            caffeine,
            stdout,
            input,
            camera,
            path,
            no_source_context,
            depth,
        )?),
        _ => evaluate_condition_with_globals(condition, variables, globals),
    }
}

fn evaluate_comparison_operand_with_functions(
    operand: &ComparisonOperand,
    program: &map::Program,
    variables: &HashMap<String, RuntimeValue>,
    globals: &mut HashMap<String, RuntimeValue>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    input: &mut ProgramInput<'_>,
    camera: &mut Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<RuntimeValue, ValueError> {
    match operand {
        ComparisonOperand::Expression(expression) => evaluate_function_argument_expression(
            expression,
            program,
            variables,
            globals,
            caffeine,
            stdout,
            input,
            camera,
            path,
            no_source_context,
            depth,
        ),
        ComparisonOperand::FunctionCall(name, expressions) => {
            let arguments = evaluate_function_arguments(
                expressions,
                program,
                variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )?;
            if depth >= MAX_FUNCTION_CALL_DEPTH {
                return Err(ValueError::FunctionCallDepthExceeded);
            }
            execute_function(
                program,
                name,
                &arguments,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth + 1,
            )
            .map_err(|(code, message)| ValueError::Execution(code, message))
        }
    }
}

fn compare_values(
    left: &RuntimeValue,
    operator: &Comparison,
    right: &RuntimeValue,
) -> Result<bool, ValueError> {
    let order = match (left, right) {
        (RuntimeValue::Integer(left), RuntimeValue::Integer(right)) => {
            Some(compare_signed_decimal(left, right))
        }
        (RuntimeValue::String(left), RuntimeValue::String(right)) => Some(left.cmp(right)),
        (RuntimeValue::Boolean(left), RuntimeValue::Boolean(right)) => {
            return match operator {
                Comparison::Equal => Ok(left == right),
                Comparison::NotEqual => Ok(left != right),
                _ => Err(ValueError::IncompatibleComparison),
            };
        }
        (RuntimeValue::List(left), RuntimeValue::List(right)) => {
            return match operator {
                Comparison::Equal => {
                    Ok(RuntimeValue::List(left.clone()) == RuntimeValue::List(right.clone()))
                }
                Comparison::NotEqual => {
                    Ok(RuntimeValue::List(left.clone()) != RuntimeValue::List(right.clone()))
                }
                _ => Err(ValueError::IncompatibleComparison),
            };
        }
        (RuntimeValue::Void, _) | (_, RuntimeValue::Void) => {
            return Err(ValueError::IncompatibleComparison);
        }
        _ => {
            return match operator {
                Comparison::Equal => Ok(false),
                Comparison::NotEqual => Ok(true),
                _ => Err(ValueError::IncompatibleComparison),
            };
        }
    }
    .expect("matching non-boolean types return an ordering");
    Ok(match operator {
        Comparison::Less => order.is_lt(),
        Comparison::LessEqual => order.is_le(),
        Comparison::Greater => order.is_gt(),
        Comparison::GreaterEqual => order.is_ge(),
        Comparison::Equal => order.is_eq(),
        Comparison::NotEqual => order.is_ne(),
    })
}

fn evaluate_return_value(
    value: &map::ReturnValue,
    program: &map::Program,
    variables: &HashMap<String, RuntimeValue>,
    globals: &mut HashMap<String, RuntimeValue>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    input: &mut ProgramInput<'_>,
    camera: &mut Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<RuntimeValue, ValueError> {
    match value {
        map::ReturnValue::Void => Ok(RuntimeValue::Void),
        map::ReturnValue::Expression(expression) => evaluate_function_argument_expression(
            expression,
            program,
            variables,
            globals,
            caffeine,
            stdout,
            input,
            camera,
            path,
            no_source_context,
            depth,
        ),
        map::ReturnValue::FunctionCall(name, expressions) => {
            let arguments = evaluate_function_arguments(
                expressions,
                program,
                variables,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )?;
            if depth >= MAX_FUNCTION_CALL_DEPTH {
                return Err(ValueError::FunctionCallDepthExceeded);
            }
            execute_function(
                program,
                name,
                &arguments,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth + 1,
            )
            .map_err(|(code, message)| ValueError::Execution(code, message))
        }
        map::ReturnValue::Condition(condition) => evaluate_condition_with_functions(
            condition,
            program,
            variables,
            globals,
            caffeine,
            stdout,
            input,
            camera,
            path,
            no_source_context,
            depth,
        )
        .map(RuntimeValue::Boolean),
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum CliOption {
    Help,
    Version,
    SpiderCam,
    SpiderCamStep,
    Strict,
    NoSourceContext,
    CoordinateMode,
    ExperimentalFunctions,
    InputFile,
}

enum CliError {
    Message(u8, String),
    Reported(u8),
}

impl From<(u8, String)> for CliError {
    fn from((code, message): (u8, String)) -> Self {
        Self::Message(code, message)
    }
}

fn looks_like_cli_option(argument: &std::ffi::OsStr) -> bool {
    let bytes = argument.as_encoded_bytes();
    let numeric_prefix = match bytes.strip_prefix(b"-") {
        Some([digit, ..]) if digit.is_ascii_digit() => true,
        Some([b'.', digit, ..]) if digit.is_ascii_digit() => true,
        _ => false,
    };
    bytes.starts_with(b"-") && bytes != b"-" && !numeric_prefix
}

fn resolve_cli_option(argument: &std::ffi::OsStr) -> Result<Option<CliOption>, String> {
    let bytes = argument.as_encoded_bytes();
    if bytes == b"-h" {
        return Ok(Some(CliOption::Help));
    }
    if !bytes.starts_with(b"--") || bytes == b"--" {
        return Ok(None);
    }
    let name = bytes.split(|&byte| byte == b'=').next().unwrap_or(bytes);
    let options: &[(&[u8], CliOption)] = &[
        (b"--help", CliOption::Help),
        (b"--version", CliOption::Version),
        (b"--spidercam", CliOption::SpiderCam),
        (b"--spidercam-step", CliOption::SpiderCamStep),
        (b"--strict-unreachable", CliOption::Strict),
        (b"--no-source-context", CliOption::NoSourceContext),
        (b"--coordinate-mode", CliOption::CoordinateMode),
        (
            b"--experimental-functions",
            CliOption::ExperimentalFunctions,
        ),
        (b"--input-file", CliOption::InputFile),
    ];
    let mut matching = options
        .iter()
        .filter(|(candidate, _)| candidate.starts_with(name));
    let first = matching.next();
    let selected = if let Some(exact) = options.iter().find(|(candidate, _)| *candidate == name) {
        Some(exact.1)
    } else if matching.next().is_some() {
        return Err(format!("ambiguous option: {}", argument.to_string_lossy()));
    } else {
        first.map(|(_, option)| *option)
    };
    if selected.is_some()
        && name.len() != bytes.len()
        && !matches!(
            selected,
            Some(CliOption::CoordinateMode | CliOption::InputFile)
        )
    {
        return Err(format!(
            "option does not accept a value: {}",
            argument.to_string_lossy()
        ));
    }
    Ok(selected)
}

fn render_map(
    program: &map::Program,
    warnings: &[map::Warning],
    stdout: &mut impl Write,
) -> io::Result<()> {
    render_map_inner(program, warnings, stdout, true)?;
    stdout.flush()
}

fn render_map_inner(
    program: &map::Program,
    warnings: &[map::Warning],
    stdout: &mut impl Write,
    include_source: bool,
) -> io::Result<()> {
    if include_source {
        writeln!(stdout, "Source:")?;
        for (index, line) in program.source_lines.iter().enumerate() {
            writeln!(stdout, "{:>4} | {line}", index + 1)?;
        }
    }
    writeln!(stdout, "Execution boxes (source code-point columns):")?;

    let visible_nodes: Vec<_> = program
        .nodes
        .iter()
        .enumerate()
        .filter_map(|(index, node)| {
            (!matches!(&node.kind, map::BoxKind::Label(_))).then_some(index)
        })
        .collect();
    let mut display_ids = vec![None; program.nodes.len()];
    for (display_index, &node_index) in visible_nodes.iter().enumerate() {
        display_ids[node_index] = Some(display_index + 1);
    }
    let mut outgoing = Vec::with_capacity(program.nodes.len());
    for node in &program.nodes {
        let mut targets = node.exits.into_iter().flatten().collect::<Vec<_>>();
        match &node.kind {
            map::BoxKind::Break {
                target: Some(loop_index),
            } => {
                if let Some(target) = program.nodes[*loop_index].exits[1] {
                    targets.push(target);
                }
            }
            map::BoxKind::Continue {
                target: Some(loop_index),
            } => targets.push(*loop_index),
            _ => {}
        }
        outgoing.push(targets);
    }
    let mut incoming = vec![Vec::new(); program.nodes.len()];
    for &source in &visible_nodes {
        for &target in &outgoing[source] {
            if display_ids.get(target).and_then(|id| *id).is_some() {
                incoming[target].push(source);
            }
        }
    }

    for (display_index, &node_index) in visible_nodes.iter().enumerate() {
        let node = &program.nodes[node_index];
        let line_number = node.row as usize + 2;
        let line = program
            .source_lines
            .get(line_number - 1)
            .ok_or_else(|| io::Error::other("compiled box points outside source"))?;
        let source_column = node.left as usize;
        let source_width = (node.right - node.left) as usize;
        let box_source: String = line
            .chars()
            .skip(source_column)
            .take(source_width)
            .collect();
        let position = format!("({line_number}:{})", source_column + 1);
        let target_name = |target: usize| {
            display_ids
                .get(target)
                .and_then(|id| *id)
                .map_or_else(|| "(non-executable)".to_string(), |id| format!("#{id}"))
        };

        let sources = incoming[node_index]
            .iter()
            .filter_map(|&source| display_ids[source].map(|id| format!("#{id}")))
            .collect::<Vec<_>>();
        write!(
            stdout,
            "  #{} {box_source} {position} from: {} |",
            display_index + 1,
            if sources.is_empty() {
                if matches!(&node.kind, map::BoxKind::Start) {
                    "(entry)".to_string()
                } else {
                    "(none)".to_string()
                }
            } else {
                sources.join(", ")
            }
        )?;
        if matches!(
            &node.kind,
            map::BoxKind::If(_)
                | map::BoxKind::While(_)
                | map::BoxKind::For { .. }
                | map::BoxKind::Each { .. }
        ) {
            let paths = [("true", node.exits[0]), ("false", node.exits[1])]
                .into_iter()
                .filter_map(|(label, target)| {
                    target.map(|target| format!("{label}: {}", target_name(target)))
                })
                .collect::<Vec<_>>();
            if paths.is_empty() {
                write!(stdout, " next: (exit)")?;
            } else {
                write!(stdout, " next: {}", paths.join(", "))?;
            }
        } else if matches!(&node.kind, map::BoxKind::Eat { .. }) {
            let paths = [("input", node.exits[0]), ("done", node.exits[1])]
                .into_iter()
                .filter_map(|(label, target)| {
                    target.map(|target| format!("{label}: {}", target_name(target)))
                })
                .collect::<Vec<_>>();
            if paths.is_empty() {
                write!(stdout, " next: (exit)")?;
            } else {
                write!(stdout, " next: {}", paths.join(", "))?;
            }
        } else if let Some(&target) = outgoing[node_index].first() {
            write!(stdout, " next: {}", target_name(target))?;
        } else {
            write!(stdout, " next: (exit)")?;
        }
        if warnings
            .iter()
            .any(|warning| warning.row == line_number && warning.column == source_column + 1)
        {
            write!(stdout, " [unreachable]")?;
        }
        writeln!(stdout)?;
    }
    for name in &program.function_order {
        let function = program
            .functions
            .get(name)
            .expect("function order is valid");
        writeln!(
            stdout,
            "Function {} (source code-point columns):",
            safe_display(name)
        )?;
        render_map_inner(&function.program, warnings, stdout, false)?;
    }
    Ok(())
}

fn unicode_data_directory() -> Result<PathBuf, String> {
    if let Some(directory) = env::var_os("DRUNKSPIDER_UNICODE_DATA") {
        let directory = PathBuf::from(directory);
        if directory.as_os_str().is_empty() {
            return Err(
                "DRUNKSPIDER_UNICODE_DATA must name a non-empty Unicode data directory when set"
                    .into(),
            );
        }
        return Ok(directory);
    }

    let executable = env::current_exe()
        .map_err(|error| format!("cannot locate executable for bundled Unicode data: {error}"))?;
    let executable_directory = executable
        .parent()
        .ok_or("cannot locate executable directory for bundled Unicode data")?;
    for ancestor in executable_directory.ancestors().take(6) {
        let candidate = ancestor.join("unicode-data/18.0.0");
        if candidate.is_dir() {
            return Ok(candidate);
        }
    }

    Err("bundled Unicode 18.0 data directory not found near executable".into())
}

fn write_help() -> Result<(), CliError> {
    let mut stdout = io::stdout().lock();
    stdout
        .write_all(
            b"usage: drunkspider-rust-experiment [OPTIONS] {run|check|map} FILE\n\
\n\
Commands:\n\
  run                   execute the source map\n\
  check                 validate the source map without executing it\n\
  map                   preview source and list box connections\n\
\n\
Options:\n\
  -h, --help            show this help and exit\n\
  --version             show release and experimental Unicode versions\n\
  --spidercam           show live box states on stderr (run only)\n\
  --spidercam-step      show box states and wait for Enter or q (run only)\n\
  --strict-unreachable  reject unreachable boxes\n\
  --no-source-context   omit source lines and markers from diagnostics\n\
  --coordinate-mode MODE  legacy (default) or experimental Unicode 18.0.0\n\
                          display cells (limited grapheme support; unsupported\n\
                          clusters are errors)\n\
  --experimental-functions enable experimental scalar functions, input boxes and logical conditions\n\
  --input-file FILE     read experimental-function input from FILE instead of stdin\n\
  --                    treat following arguments as positional values\n",
        )
        .and_then(|_| stdout.flush())
        .map_err(|error| {
            (
                1,
                format!("help output failed; some output may already have been written: {error}"),
            )
        })
        .map_err(Into::into)
}

fn run() -> Result<(), CliError> {
    let arguments: Vec<_> = env::args_os().skip(1).collect();
    let version_option_present = arguments
        .iter()
        .take_while(|argument| argument.as_encoded_bytes() != b"--")
        .any(|argument| argument.as_encoded_bytes() == b"--version");
    if version_option_present
        && !(arguments.len() == 1 && arguments[0].as_encoded_bytes() == b"--version")
    {
        return Err((2, "--version must be specified alone".into()).into());
    }
    if arguments.len() == 1 && arguments[0].as_encoded_bytes() == b"--version" {
        let mut stdout = io::stdout().lock();
        let version_output = format!(
            "DrunkSpider {}\ndisplay Unicode 18.0.0 (experimental)\n",
            env!("CARGO_PKG_VERSION")
        );
        return stdout
            .write_all(version_output.as_bytes())
            .and_then(|_| stdout.flush())
            .map_err(|error| {
                (
                    1,
                    format!(
                        "version output failed; some output may already have been written: {error}"
                    ),
                )
            })
            .map_err(Into::into);
    }
    let help_requested = arguments
        .iter()
        .take_while(|argument| argument.as_encoded_bytes() != b"--")
        .any(|argument| matches!(resolve_cli_option(argument), Ok(Some(CliOption::Help))));
    if help_requested {
        return write_help();
    }
    let mut options_finished = false;
    let mut command_seen = false;
    let mut index = 0;
    while index < arguments.len() {
        let argument = &arguments[index];
        if !options_finished && argument == "--" {
            options_finished = true;
            index += 1;
            continue;
        }
        let option = if options_finished {
            None
        } else {
            match resolve_cli_option(argument) {
                Ok(option) => option,
                Err(_) => break,
            }
        };
        if option == Some(CliOption::Help) {
            return write_help();
        }
        if matches!(
            option,
            Some(CliOption::CoordinateMode | CliOption::InputFile)
        ) && !argument.as_encoded_bytes().contains(&b'=')
        {
            index += 2;
            continue;
        }
        if !command_seen && (options_finished || !looks_like_cli_option(argument)) {
            command_seen = true;
            if argument != "run" && argument != "check" && argument != "map" {
                break;
            }
        }
        index += 1;
    }
    let mut command = None;
    let mut options_finished = false;
    let mut path = None;
    let mut unrecognized_arguments = Vec::new();
    let mut strict = false;
    let mut strict_duplicated = false;
    let mut spidercam = false;
    let mut spidercam_duplicated = false;
    let mut spidercam_step = false;
    let mut spidercam_step_duplicated = false;
    let mut no_source_context = false;
    let mut no_source_context_duplicated = false;
    let mut coordinate_mode = None;
    let mut coordinate_mode_duplicated = false;
    let mut experimental_functions = false;
    let mut experimental_functions_duplicated = false;
    let mut input_file: Option<OsString> = None;
    let mut input_file_duplicated = false;
    let mut arguments = arguments.into_iter().peekable();
    while let Some(argument) = arguments.next() {
        if !options_finished && argument == "--" {
            options_finished = true;
            continue;
        }
        let option = if options_finished {
            None
        } else {
            resolve_cli_option(&argument).map_err(|message| (2, message))?
        };
        if option == Some(CliOption::Version) {
            return Err((2, "--version must be specified alone".into()).into());
        }
        if option == Some(CliOption::CoordinateMode) {
            let duplicate = coordinate_mode.is_some();
            let bytes = argument.as_encoded_bytes();
            let value = if let Some(equal) = bytes.iter().position(|byte| *byte == b'=') {
                bytes[equal + 1..].to_vec()
            } else {
                arguments
                    .next()
                    .ok_or((2, "--coordinate-mode requires a value".into()))?
                    .as_encoded_bytes()
                    .to_vec()
            };
            if value.is_empty() {
                return Err((2, "--coordinate-mode requires a value".into()).into());
            }
            let value = match value.as_slice() {
                b"legacy" => false,
                b"display" => true,
                _ => {
                    return Err((
                        2,
                        "invalid coordinate mode; choose legacy or display".into(),
                    )
                        .into());
                }
            };
            if duplicate {
                coordinate_mode_duplicated = true;
            } else {
                coordinate_mode = Some(value);
            }
        } else if option == Some(CliOption::InputFile) {
            let duplicate = input_file.is_some();
            input_file_duplicated |= duplicate;
            let bytes = argument.as_encoded_bytes();
            let value = if let Some(equal) = bytes.iter().position(|byte| *byte == b'=') {
                let path_bytes = &bytes[equal + 1..];
                if path_bytes.is_empty() {
                    return Err((2, "--input-file requires a non-empty path".into()).into());
                }
                #[cfg(unix)]
                {
                    use std::os::unix::ffi::OsStringExt;
                    OsString::from_vec(path_bytes.to_vec())
                }
                #[cfg(not(unix))]
                {
                    OsString::from(
                        String::from_utf8(path_bytes.to_vec())
                            .map_err(|_| (2, "--input-file path must be valid UTF-8".into()))?,
                    )
                }
            } else {
                arguments
                    .next()
                    .filter(|value| !value.is_empty() && !looks_like_cli_option(value))
                    .ok_or((2, "--input-file requires a non-empty path".into()))?
            };
            if !duplicate {
                input_file = Some(value);
            }
        } else if option == Some(CliOption::Strict) {
            strict_duplicated |= strict;
            strict = true;
        } else if option == Some(CliOption::NoSourceContext) {
            no_source_context_duplicated |= no_source_context;
            no_source_context = true;
        } else if option == Some(CliOption::SpiderCam) {
            spidercam_duplicated |= spidercam;
            spidercam = true;
        } else if option == Some(CliOption::SpiderCamStep) {
            spidercam_step_duplicated |= spidercam_step;
            spidercam_step = true;
        } else if option == Some(CliOption::ExperimentalFunctions) {
            experimental_functions_duplicated |= experimental_functions;
            experimental_functions = true;
        } else if !options_finished && looks_like_cli_option(&argument) {
            unrecognized_arguments.push(argument);
        } else if command.is_none() {
            if argument != "run" && argument != "check" && argument != "map" {
                return Err((
                    2,
                    format!(
                        "invalid command {:?}; choose run, check, or map",
                        argument.to_string_lossy()
                    ),
                )
                    .into());
            }
            command = Some(argument);
        } else if path.is_none() {
            path = Some(argument);
        } else {
            unrecognized_arguments.push(argument);
        }
    }
    let command = command.ok_or((
        2,
        "usage: drunkspider-rust-experiment {run|check|map} FILE".into(),
    ))?;
    let path = path.ok_or((
        2,
        "usage: drunkspider-rust-experiment {run|check|map} FILE [--strict-unreachable]".into(),
    ))?;
    if !unrecognized_arguments.is_empty() {
        let arguments = unrecognized_arguments
            .iter()
            .map(|argument| argument.to_string_lossy().into_owned())
            .collect::<Vec<_>>()
            .join(" ");
        return Err((2, format!("unrecognized arguments: {arguments}")).into());
    }
    if spidercam_duplicated {
        return Err((2, "--spidercam may only be specified once".into()).into());
    }
    if spidercam_step_duplicated {
        return Err((2, "--spidercam-step may only be specified once".into()).into());
    }
    if strict_duplicated {
        return Err((2, "--strict-unreachable may only be specified once".into()).into());
    }
    if no_source_context_duplicated {
        return Err((2, "--no-source-context may only be specified once".into()).into());
    }
    if coordinate_mode_duplicated {
        return Err((2, "--coordinate-mode may only be specified once".into()).into());
    }
    if experimental_functions_duplicated {
        return Err((
            2,
            "--experimental-functions may only be specified once".into(),
        )
            .into());
    }
    if input_file_duplicated {
        return Err((2, "--input-file may only be specified once".into()).into());
    }
    if command != "run" && (spidercam || spidercam_step) {
        return Err((
            2,
            "--spidercam and --spidercam-step are only available with run".into(),
        )
            .into());
    }
    if input_file.is_some() && command != "run" {
        return Err((2, "--input-file is only available with run".into()).into());
    }
    if input_file.is_some() && !experimental_functions {
        return Err((2, "--input-file requires --experimental-functions".into()).into());
    }
    let bytes = fs::read(&path).map_err(|error| {
        (
            2,
            format!(
                "cannot read {}: {}",
                safe_display_path(Path::new(&path)),
                safe_display(&error.to_string())
            ),
        )
    })?;
    let source = String::from_utf8(bytes.clone()).map_err(|error| {
        let utf8_error = error.utf8_error();
        let invalid_index = utf8_error.valid_up_to();
        let prefix = &bytes[..invalid_index];
        let line = prefix.iter().filter(|&&byte| byte == b'\n').count() + 1;
        let last_newline = prefix.iter().rposition(|&byte| byte == b'\n');
        let column = invalid_index - last_newline.map_or(0, |index| index + 1) + 1;
        let invalid = bytes.get(invalid_index).copied().unwrap_or(0);
        (
            2,
            format!(
                "{}: {}",
                safe_display_path(Path::new(&path)),
                safe_display(&format!(
                    "invalid UTF-8 at byte {} (line {}, byte-column {}, 0x{:02X})",
                    invalid_index + 1,
                    line,
                    column,
                    invalid
                ))
            ),
        )
    })?;
    let mut warnings = Vec::new();
    let display_mode = coordinate_mode.unwrap_or(false);
    let width_data = if display_mode {
        let directory = unicode_data_directory().map_err(|error| (2, error))?;
        Some(unicode_width::WidthData::load(&directory).map_err(|error| {
            (
                2,
                format!("cannot load experimental Unicode 18.0 data: {error}"),
            )
        })?)
    } else {
        None
    };
    let measure = |text: &str| {
        width_data
            .as_ref()
            .ok_or_else(|| {
                unicode_width::ClusterWidthError::new(text, "display width data is not loaded")
            })?
            .display_segments(text)
    };
    let result = if display_mode {
        compile_with_options(
            &source,
            &mut warnings,
            Some(&measure),
            experimental_functions,
        )
    } else {
        compile_with_options(&source, &mut warnings, None, experimental_functions)
    };
    let normalized = source
        .strip_prefix('\u{feff}')
        .unwrap_or(&source)
        .replace("\r\n", "\n");
    let source_lines: Vec<_> = normalized.split('\n').collect();
    let warning_diagnostics = warnings.iter().map(|warning| {
        render_diagnostic(
            Path::new(&path),
            warning.row,
            warning.column,
            (!no_source_context).then_some(source_lines[warning.row - 1]),
            "warning",
            "unreachable box: no path from [start]",
            "Connect this box to the execution path, or remove it.",
        )
    });
    write_warnings(&mut io::stderr().lock(), warning_diagnostics).map_err(|error| {
        (
            1,
            format!(
                "{}: warning output failed; some diagnostics may already have been written: {error}",
                safe_display_path(Path::new(&path))
            ),
        )
    })?;
    let program = result.map_err(|error| match error {
        CompileError::Source(message) => (
            2,
            format!("{}: {message}", safe_display_path(Path::new(&path))),
        )
            .into(),
        CompileError::Map(map::MapError::Message(message)) => {
            (2, format!("compile error: {message}")).into()
        }
        CompileError::Map(map::MapError::Diagnostics { positions, message }) => {
            let diagnostics = positions.into_iter().map(|(row, column)| {
                render_diagnostic(
                    Path::new(&path),
                    row,
                    column,
                    (!no_source_context).then_some(source_lines[row - 1]),
                    "error",
                    message,
                    "",
                )
            });
            report_compile_diagnostics(&mut io::stderr().lock(), diagnostics)
        }
        CompileError::Map(map::MapError::Connections(errors)) => {
            let diagnostics = errors.into_iter().map(|error| {
                render_diagnostic(
                    Path::new(&path),
                    error.row,
                    error.column,
                    (!no_source_context).then_some(source_lines[error.row - 1]),
                    "error",
                    &error.message,
                    &error.hint,
                )
            });
            report_compile_diagnostics(&mut io::stderr().lock(), diagnostics)
        }
    })?;
    if strict && !warnings.is_empty() {
        let message = if command != "run" {
            "--strict-unreachable rejects unreachable boxes"
        } else {
            "--strict-unreachable prevents execution"
        };
        return Err((
            2,
            format!(
                "{}: error: {}",
                safe_display_path(Path::new(&path)),
                safe_display(message)
            ),
        )
            .into());
    }
    if command == "check" {
        return Ok(());
    }
    if command == "map" {
        return render_map(&program, &warnings, &mut io::stdout().lock())
            .map_err(|error| {
                (
                    1,
                    format!(
                        "map output failed; some output may already have been written: {error}"
                    ),
                )
            })
            .map_err(Into::into);
    }
    if spidercam_step
        && input_file.is_none()
        && (program
            .nodes
            .iter()
            .any(|node| matches!(node.kind, map::BoxKind::Eat { .. }))
            || program.functions.values().any(|function| {
                function
                    .program
                    .nodes
                    .iter()
                    .any(|node| matches!(node.kind, map::BoxKind::Eat { .. }))
            }))
    {
        return Err((
            2,
            "program input with --spidercam-step requires --input-file to separate control input"
                .into(),
        )
            .into());
    }
    let mut program_input = if let Some(input_path) = input_file {
        let bytes = fs::read(&input_path).map_err(|error| {
            (
                2,
                format!(
                    "cannot read input file {}: {}",
                    safe_display_path(Path::new(&input_path)),
                    safe_display(&error.to_string())
                ),
            )
        })?;
        std::str::from_utf8(&bytes).map_err(|error| {
            (
                2,
                format!(
                    "input file {} is not valid UTF-8 at byte {}",
                    safe_display_path(Path::new(&input_path)),
                    error.valid_up_to() + 1
                ),
            )
        })?;
        Some(Cursor::new(bytes))
    } else {
        None
    };
    let mut stdout = io::stdout().lock();
    if spidercam_step {
        let mut control_input = io::stdin().lock();
        let mut stderr = io::stderr().lock();
        let mut camera = SpiderCam {
            output: &mut stderr,
            input: &mut control_input,
            step: true,
            step_count: 0,
            display_mode_notice_pending: display_mode,
            safe_display_notice_pending: program
                .source_lines
                .iter()
                .any(|line| escape_external_content(line).1),
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| safe_display(line))
                .collect(),
        };
        if let Some(input) = program_input.as_mut() {
            execute_with_input(
                &program,
                &mut stdout,
                Some(&mut camera),
                Path::new(&path),
                no_source_context,
                input,
            )?;
        } else {
            let mut empty = io::empty();
            execute_with_input(
                &program,
                &mut stdout,
                Some(&mut camera),
                Path::new(&path),
                no_source_context,
                &mut empty,
            )?;
        }
    } else if spidercam {
        let mut camera_input = io::empty();
        let mut stderr = io::stderr().lock();
        let mut camera = SpiderCam {
            output: &mut stderr,
            input: &mut camera_input,
            step: false,
            step_count: 0,
            display_mode_notice_pending: display_mode,
            safe_display_notice_pending: program
                .source_lines
                .iter()
                .any(|line| escape_external_content(line).1),
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| safe_display(line))
                .collect(),
        };
        if let Some(input) = program_input.as_mut() {
            execute_with_input(
                &program,
                &mut stdout,
                Some(&mut camera),
                Path::new(&path),
                no_source_context,
                input,
            )?;
        } else {
            let mut stdin = io::stdin().lock();
            execute_with_input(
                &program,
                &mut stdout,
                Some(&mut camera),
                Path::new(&path),
                no_source_context,
                &mut stdin,
            )?;
        }
    } else if let Some(input) = program_input.as_mut() {
        execute_with_input(
            &program,
            &mut stdout,
            None,
            Path::new(&path),
            no_source_context,
            input,
        )?;
    } else {
        let mut stdin = io::stdin().lock();
        execute_with_input(
            &program,
            &mut stdout,
            None,
            Path::new(&path),
            no_source_context,
            &mut stdin,
        )?;
    }
    Ok(())
}

fn write_warnings(
    stderr: &mut impl Write,
    diagnostics: impl IntoIterator<Item = String>,
) -> io::Result<()> {
    for diagnostic in diagnostics {
        writeln!(stderr, "{diagnostic}")?;
        stderr.flush()?;
    }
    Ok(())
}

fn report_compile_diagnostics(
    stderr: &mut impl Write,
    diagnostics: impl IntoIterator<Item = String>,
) -> CliError {
    for diagnostic in diagnostics {
        if writeln!(stderr, "{diagnostic}")
            .and_then(|_| stderr.flush())
            .is_err()
        {
            return CliError::Reported(1);
        }
    }
    CliError::Reported(2)
}

#[cfg(test)]
fn execute(program: &map::Program, stdout: &mut impl Write) -> Result<u32, (u8, String)> {
    execute_with_camera(program, stdout, None, Path::new("<source>"), false)
}

fn runtime_diagnostic(
    program: &map::Program,
    node: &map::BoxNode,
    path: &Path,
    message: &str,
    hint: &str,
    no_source_context: bool,
) -> (u8, String) {
    let row = node.row as usize + 2;
    let column = node.left as usize + 1;
    runtime_diagnostic_at(program, row, column, path, message, hint, no_source_context)
}

fn function_call_depth_diagnostic(
    program: &map::Program,
    node: &map::BoxNode,
    path: &Path,
    no_source_context: bool,
) -> (u8, String) {
    runtime_diagnostic(
        program,
        node,
        path,
        &format!("function call depth exceeds {MAX_FUNCTION_CALL_DEPTH}"),
        "",
        no_source_context,
    )
}

fn runtime_diagnostic_at(
    program: &map::Program,
    row: usize,
    column: usize,
    path: &Path,
    message: &str,
    hint: &str,
    no_source_context: bool,
) -> (u8, String) {
    let line = &program.source_lines[row - 1];
    (
        1,
        render_diagnostic(
            path,
            row,
            column,
            (!no_source_context).then_some(line),
            "error",
            message,
            hint,
        ),
    )
}

const DIAGNOSTIC_SOURCE_LINE_MAX_BYTES: usize = 512;
const BIDI_CONTROL_CODEPOINTS: [u32; 12] = [
    0x061c, 0x200e, 0x200f, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e, 0x2066, 0x2067, 0x2068, 0x2069,
];

fn needs_visible_escape(ch: char) -> bool {
    let codepoint = ch as u32;
    codepoint <= 0x1f
        || (0x7f..=0x9f).contains(&codepoint)
        || BIDI_CONTROL_CODEPOINTS.contains(&codepoint)
        || matches!(codepoint, 0x200b | 0x2028 | 0x2029 | 0xfeff)
}

fn escape_external_content(value: &str) -> (String, bool) {
    let mut content = String::new();
    let mut escaped = false;
    for ch in value.chars() {
        if needs_visible_escape(ch) {
            content.push_str(&format!("\\u{{{:04X}}}", ch as u32));
            escaped = true;
        } else if ch == '\\' {
            content.push_str("\\\\");
        } else if ch == '"' {
            content.push_str("\\\"");
        } else {
            content.push(ch);
        }
    }
    (content, escaped)
}

fn safe_display(value: &str) -> String {
    let (content, escaped) = escape_external_content(value);
    let label = if escaped { "escaped" } else { "raw" };
    format!("[{label}] \"{content}\"")
}

#[cfg(unix)]
fn safe_display_path(path: &Path) -> String {
    let bytes = path.as_os_str().as_bytes();
    let mut content = String::new();
    let mut escaped = false;
    let mut offset = 0;
    while offset < bytes.len() {
        match std::str::from_utf8(&bytes[offset..]) {
            Ok(value) => {
                let (part, part_escaped) = escape_external_content(value);
                content.push_str(&part);
                escaped |= part_escaped;
                break;
            }
            Err(error) => {
                let valid_length = error.valid_up_to();
                if valid_length > 0 {
                    let valid = std::str::from_utf8(&bytes[offset..offset + valid_length]).unwrap();
                    let (part, _) = escape_external_content(valid);
                    content.push_str(&part);
                }
                let invalid_start = offset + valid_length;
                let invalid_length = error.error_len().unwrap_or(bytes.len() - invalid_start);
                for byte in &bytes[invalid_start..invalid_start + invalid_length] {
                    content.push_str(&format!("\\x{byte:02X}"));
                }
                escaped = true;
                offset = invalid_start + invalid_length;
            }
        }
    }
    let label = if escaped { "escaped" } else { "raw" };
    format!("[{label}] \"{content}\"")
}

#[cfg(not(unix))]
fn safe_display_path(path: &Path) -> String {
    safe_display(&path.to_string_lossy())
}

fn bounded_safe_marked_line(line: &str, column: usize) -> Option<String> {
    let chars: Vec<char> = line.chars().collect();
    let index = if column == 0 { chars.len() } else { column - 1 };
    let at_end = index >= chars.len();
    let char_index = if at_end { chars.len() } else { index };
    let tokens: Vec<_> = chars
        .iter()
        .map(|ch| escape_external_content(&ch.to_string()).0)
        .collect();
    let target = if at_end {
        String::new()
    } else {
        tokens[index].clone()
    };
    let core = format!(">>{target}<<");
    let left = &tokens[..char_index];
    let right_start = char_index + usize::from(!at_end);
    let right = &tokens[right_start..];
    let mut left_sizes = vec![0usize];
    for token in left {
        left_sizes.push(left_sizes.last().copied().unwrap_or(0) + token.len());
    }
    let mut right_sizes = vec![0usize];
    for token in right {
        right_sizes.push(right_sizes.last().copied().unwrap_or(0) + token.len());
    }
    let left_candidates: Vec<_> = (0..=left.len())
        .rev()
        .filter_map(|omitted| {
            let context = left_sizes[left.len()] - left_sizes[omitted];
            (context <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES).then_some((omitted, context))
        })
        .collect();
    let right_candidates: Vec<_> = (0..=right.len())
        .filter_map(|selected| {
            let context = right_sizes[selected];
            (context <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES)
                .then_some((right.len() - selected, context))
        })
        .collect();
    let mut escape_prefix = vec![0usize];
    for ch in &chars {
        escape_prefix.push(
            escape_prefix.last().copied().unwrap_or(0) + usize::from(needs_visible_escape(*ch)),
        );
    }
    let mut best: Option<(usize, usize, &str, &str)> = None;
    let mut best_key: Option<(isize, usize, isize)> = None;
    for (omitted_left, left_context) in left_candidates {
        for (omitted_right, right_context) in &right_candidates {
            let left_truncated = omitted_left > 0;
            let right_truncated = *omitted_right > 0;
            let truncation = if left_truncated && right_truncated {
                " [truncated: left,right]"
            } else if left_truncated {
                " [truncated: left]"
            } else if right_truncated {
                " [truncated: right]"
            } else {
                ""
            };
            let right_end = chars.len() - *omitted_right;
            let has_visible_escape = escape_prefix[right_end] > escape_prefix[omitted_left];
            let label = if has_visible_escape {
                "[escaped]"
            } else {
                "[raw]"
            };
            let size =
                label.len() + 3 + core.len() + left_context + *right_context + truncation.len();
            if size > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES {
                continue;
            }
            let context_total = left_context + *right_context;
            let key = (
                -(context_total as isize),
                left_context.abs_diff(*right_context),
                -(left_context as isize),
            );
            if best_key.is_none_or(|current| key < current) {
                best_key = Some(key);
                best = Some((omitted_left, *omitted_right, truncation, label));
            }
        }
    }
    let (omitted_left, omitted_right, truncation, label) = best?;
    if !truncation.is_empty() && chars.iter().any(|ch| !ch.is_ascii()) {
        return None;
    }
    let right_end = right.len() - omitted_right;
    let mut content = left[omitted_left..].concat();
    content.push_str(&core);
    content.push_str(&right[..right_end].concat());
    content.push_str(truncation);
    Some(format!("{label} \"{content}\""))
}

#[cfg(test)]
fn bounded_marked_line(line: &str, column: usize) -> String {
    let chars: Vec<char> = line.chars().collect();
    let index = if column == 0 { chars.len() } else { column - 1 };
    let (target, char_index) = if index >= chars.len() {
        ("".to_string(), chars.len())
    } else {
        (chars[index].to_string(), index)
    };

    let left = &chars[..char_index];
    let right: Vec<char> = chars[char_index + usize::from(index < chars.len())..].to_vec();
    let core = format!(">>{target}<<");

    let mut left_sizes = vec![0usize];
    for ch in left {
        left_sizes.push(left_sizes.last().copied().unwrap_or(0) + ch.len_utf8());
    }
    let mut right_sizes = vec![0usize];
    for ch in &right {
        right_sizes.push(right_sizes.last().copied().unwrap_or(0) + ch.len_utf8());
    }

    let mut best: Option<(usize, usize, &str)> = None;
    let mut best_key: Option<(isize, usize, isize)> = None;
    for omitted_left in 0..=left.len() {
        let left_context = left_sizes[left.len()] - left_sizes[omitted_left];
        for omitted_right in 0..=right.len() {
            let right_context = right_sizes[right.len() - omitted_right];
            let left_truncated = omitted_left > 0;
            let right_truncated = omitted_right > 0;
            let label = if left_truncated && right_truncated {
                " [truncated: left,right]"
            } else if left_truncated {
                " [truncated: left]"
            } else if right_truncated {
                " [truncated: right]"
            } else {
                ""
            };
            let size = core.len() + left_context + right_context + label.len();
            if size > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES {
                continue;
            }
            let context_total = left_context + right_context;
            let key = (
                -(context_total as isize),
                left_context.abs_diff(right_context),
                -(left_context as isize),
            );
            if best_key.is_none() || key < best_key.unwrap() {
                best_key = Some(key);
                best = Some((omitted_left, right.len() - omitted_right, label));
            }
        }
    }

    let Some((omitted_left, right_selected, label)) = best else {
        return core;
    };
    let left_text: String = left[omitted_left..].iter().collect();
    let right_text: String = right[..right_selected].iter().collect();
    format!("{left_text}{core}{right_text}{label}")
}

fn render_diagnostic(
    path: &Path,
    row: usize,
    column: usize,
    line: Option<&str>,
    severity: &str,
    message: &str,
    hint: &str,
) -> String {
    let mut result = format!(
        "{}:{row}:{column}: {severity}: {}\n  location: line {row}, column {column} (code-point offset, not display cells)",
        safe_display_path(path),
        safe_display(message)
    );
    if let Some(line) = line {
        if let Some(marked) = bounded_safe_marked_line(line, column) {
            result.push_str(&format!("\n  {row} | {marked}"));
        } else {
            result.push_str("\n  source context omitted: cannot safely bound this line");
        }
    }
    if !hint.is_empty() {
        result.push_str(&format!("\n  hint: {}", safe_display(hint)));
    }
    result
}

fn undefined_diagnostic(
    error: ValueError,
    program: &map::Program,
    node: &map::BoxNode,
    path: &Path,
    variables: &HashMap<String, RuntimeValue>,
    no_source_context: bool,
) -> (u8, String) {
    let (name, explicit_shared) = match error {
        ValueError::Undefined(name) => (
            name.clone(),
            explicit_shared_self_assignment(program, node, &name),
        ),
        ValueError::UndefinedShared(name) => (name, true),
        ValueError::NonNumeric => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "numeric expression requires integer values",
                "Use an integer value or a numeric variable in arithmetic and function arguments.",
                no_source_context,
            );
        }
        ValueError::IncompatibleAddition => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "addition requires two numbers or two strings",
                "Keep all operands in an addition expression numeric or all string-valued.",
                no_source_context,
            );
        }
        ValueError::LengthRequiresString => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "length requires a string",
                "Pass a string value or string expression to length.",
                no_source_context,
            );
        }
        ValueError::FunctionCallDepthExceeded => {
            return function_call_depth_diagnostic(program, node, path, no_source_context);
        }
        ValueError::CaseConversionRequiresString(name) => {
            let message = format!("{name} requires a string");
            return runtime_diagnostic(
                program,
                node,
                path,
                &message,
                "Use toString in a separate box to convert numbers or booleans explicitly.",
                no_source_context,
            );
        }
        ValueError::SplitRequiresStrings => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "split requires two strings",
                "Pass a string and a separator string to split(text, separator).",
                no_source_context,
            );
        }
        ValueError::JoinRequiresStringList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "join requires a list of strings",
                "Pass a list returned by split as the first argument.",
                no_source_context,
            );
        }
        ValueError::JoinSeparatorRequiresString => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "join separator requires a string",
                "Pass a string as the second argument to join(items, separator).",
                no_source_context,
            );
        }
        ValueError::CopyListRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "copyList requires a list",
                "Pass a list value to copyList(items).",
                no_source_context,
            );
        }
        ValueError::PopRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "pop requires a list",
                "Pass a list value to pop(items).",
                no_source_context,
            );
        }
        ValueError::PopRequiresNonEmptyList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "pop requires a non-empty list",
                "Pass a non-empty list to pop(items).",
                no_source_context,
            );
        }
        ValueError::ShiftRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "shift requires a list",
                "Pass a list value to shift(items).",
                no_source_context,
            );
        }
        ValueError::ShiftRequiresNonEmptyList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "shift requires a non-empty list",
                "Pass a non-empty list to shift(items).",
                no_source_context,
            );
        }
        ValueError::RemoveValueRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "removeValue requires a list as its first argument",
                "Pass a list value as the first argument to removeValue(items, value).",
                no_source_context,
            );
        }
        ValueError::RemoveValueNotFound => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "removeValue could not find a matching value",
                "Pass a value that is present in the list to removeValue(items, value).",
                no_source_context,
            );
        }
        ValueError::ReverseRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "reverse requires a list",
                "Pass a list value to reverse(items).",
                no_source_context,
            );
        }
        ValueError::ClearRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "clear requires a list",
                "Pass a list value to clear(items).",
                no_source_context,
            );
        }
        ValueError::RemoveAtRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "removeAt requires a list",
                "Pass a list value as the first argument to removeAt(items, index).",
                no_source_context,
            );
        }
        ValueError::FindRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "find requires a list",
                "Pass a list value as the first argument to find(items, value).",
                no_source_context,
            );
        }
        ValueError::FindLastRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "findLast requires a list",
                "Pass a list value as the first argument to findLast(items, value).",
                no_source_context,
            );
        }
        ValueError::ContainsRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "contains requires a list",
                "Pass a list value as the first argument to contains(items, value).",
                no_source_context,
            );
        }
        ValueError::SortRequiresList(name) => {
            let message = format!("{name} requires a list");
            let hint = format!("Pass a list value to {name}(items).");
            return runtime_diagnostic(program, node, path, &message, &hint, no_source_context);
        }
        ValueError::SortRequiresSupportedValues(name) => {
            let message = format!("{name} requires a list containing only numbers or only strings");
            let hint = "Pass a list containing only numbers or only strings, without mixing types.";
            return runtime_diagnostic(program, node, path, &message, hint, no_source_context);
        }
        ValueError::PushRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "push requires a list as its first argument",
                "Pass a list value as the first argument to push(items, value).",
                no_source_context,
            );
        }
        ValueError::UnshiftRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "unshift requires a list as its first argument",
                "Pass a list value as the first argument to unshift(items, value).",
                no_source_context,
            );
        }
        ValueError::InsertRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "insert requires a list as its first argument",
                "Pass a list value as the first argument to insert(items, index, value).",
                no_source_context,
            );
        }
        ValueError::IndexRequiresStringOrList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "indexing requires a string or list",
                "Index a string or list value.",
                no_source_context,
            );
        }
        ValueError::IndexAssignmentRequiresList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "indexed assignment requires a list",
                "Only a list can be changed through an index.",
                no_source_context,
            );
        }
        ValueError::StringIndexRequiresInteger => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "string index requires an integer",
                "Use a numeric integer index.",
                no_source_context,
            );
        }
        ValueError::StringIndexOutOfRange => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "string index out of range",
                "String indices start at 0 and must be less than the string length.",
                no_source_context,
            );
        }
        ValueError::IndexRequiresInteger => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "list index requires an integer",
                "Use a numeric integer index.",
                no_source_context,
            );
        }
        ValueError::IndexOutOfRange => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "list index out of range",
                "List indices start at 0 and must be less than the list length.",
                no_source_context,
            );
        }
        ValueError::TrimRequiresString => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "trim requires a string",
                "Pass a string value or string expression to trim.",
                no_source_context,
            );
        }
        ValueError::NormalizeNfcRequiresString => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "normalizeNFC requires a string",
                "Pass a string value or string expression to normalizeNFC.",
                no_source_context,
            );
        }
        ValueError::ToNumberRequiresSupportedValue => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "toNumber requires a number or supported integer text",
                "Integer text must use ASCII digits, an optional leading sign, no leading zeros except 0, and at most 34 digits. Whitespace, decimals and exponents are not supported.",
                no_source_context,
            );
        }
        ValueError::ReplaceRequiresStrings => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "replace requires three strings",
                "Pass three string values to replace(text, old, new).",
                no_source_context,
            );
        }
        ValueError::ReplaceOldMustNotBeEmpty => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "replace old must not be empty",
                "Provide a nonempty string to replace. An empty replacement string deletes matches.",
                no_source_context,
            );
        }
        ValueError::SubstringRequiresString => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "substring requires a string",
                "Pass a string as the first argument to substring(text, start, end).",
                no_source_context,
            );
        }
        ValueError::SubstringStartRequiresInteger => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "substring start requires an integer",
                "Pass an integer as the start index.",
                no_source_context,
            );
        }
        ValueError::SubstringEndRequiresInteger => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "substring end requires an integer",
                "Pass an integer as the end index.",
                no_source_context,
            );
        }
        ValueError::SubstringStartMustBeNonnegative => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "substring start must be nonnegative",
                "Indices are zero-based; start is included and must be at least zero.",
                no_source_context,
            );
        }
        ValueError::SubstringEndMustBeNonnegative => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "substring end must be nonnegative",
                "Indices are zero-based; end is excluded and must be at least zero.",
                no_source_context,
            );
        }
        ValueError::SliceRequiresStringOrList => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "slicing requires a string or list",
                "Slice a string or list value.",
                no_source_context,
            );
        }
        ValueError::SliceStartRequiresInteger => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "slice start requires an integer",
                "Pass an integer as the slice start index.",
                no_source_context,
            );
        }
        ValueError::SliceEndRequiresInteger => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "slice end requires an integer",
                "Pass an integer as the slice end index.",
                no_source_context,
            );
        }
        ValueError::SliceStartMustBeNonnegative => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "slice start must be nonnegative",
                "Slice indices are zero-based and must be at least zero.",
                no_source_context,
            );
        }
        ValueError::SliceEndMustBeNonnegative => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "slice end must be nonnegative",
                "Slice indices are zero-based and must be at least zero.",
                no_source_context,
            );
        }
        ValueError::TextBuiltinRequiresStrings(name) => {
            return runtime_diagnostic(
                program,
                node,
                path,
                &format!("{name} requires two strings"),
                "Pass two string values to the text predicate or search.",
                no_source_context,
            );
        }
        ValueError::NotBoolean(name) => {
            return runtime_diagnostic(
                program,
                node,
                path,
                &format!("condition requires a boolean value: {name}"),
                "Assign a comparison or boolean result before using this variable as a condition.",
                no_source_context,
            );
        }
        ValueError::IncompatibleComparison => {
            return runtime_diagnostic(
                program,
                node,
                path,
                "ordering comparisons require values of the same type",
                "Compare two numbers or two booleans with <, <=, >, or >=.",
                no_source_context,
            );
        }
        ValueError::Execution(code, message) => return (code, message),
    };
    undefined_variable_diagnostic(
        name,
        program,
        node.row as usize + 2,
        node.left as usize + 1,
        path,
        variables,
        no_source_context,
        explicit_shared,
        None,
    )
}

fn undefined_default_diagnostic(
    error: ValueError,
    program: &map::Program,
    position: (usize, usize),
    path: &Path,
    globals: &HashMap<String, RuntimeValue>,
    no_source_context: bool,
    function_name: &str,
    parameter_name: &str,
) -> (u8, String) {
    match error {
        ValueError::Undefined(name) | ValueError::UndefinedShared(name) => {
            let context = format!(
                "This read occurred while evaluating the default value of parameter {parameter_name} in function {function_name}."
            );
            undefined_variable_diagnostic(
                name,
                program,
                position.0,
                position.1,
                path,
                globals,
                no_source_context,
                true,
                Some(&context),
            )
        }
        ValueError::NonNumeric => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "numeric expression requires integer values",
            "Use an integer value or a numeric parameter in a default expression.",
            no_source_context,
        ),
        ValueError::IncompatibleAddition => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "addition requires two numbers or two strings",
            "Keep all operands in a default expression numeric or all string-valued.",
            no_source_context,
        ),
        ValueError::LengthRequiresString => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "length requires a string",
            "Pass a string parameter or string expression to length.",
            no_source_context,
        ),
        ValueError::FunctionCallDepthExceeded => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            &format!("function call depth exceeds {MAX_FUNCTION_CALL_DEPTH}"),
            "",
            no_source_context,
        ),
        ValueError::CaseConversionRequiresString(name) => {
            let message = format!("{name} requires a string");
            runtime_diagnostic_at(
                program,
                position.0,
                position.1,
                path,
                &message,
                "Use toString in a separate box to convert numbers or booleans explicitly.",
                no_source_context,
            )
        }
        ValueError::SplitRequiresStrings => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "split requires two strings",
            "Pass a string parameter and a separator string to split(text, separator).",
            no_source_context,
        ),
        ValueError::JoinRequiresStringList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "join requires a list of strings",
            "Pass a list parameter produced by split as the first argument.",
            no_source_context,
        ),
        ValueError::JoinSeparatorRequiresString => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "join separator requires a string",
            "Pass a string parameter as the second argument to join(items, separator).",
            no_source_context,
        ),
        ValueError::CopyListRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "copyList requires a list",
            "Pass a list parameter to copyList(items).",
            no_source_context,
        ),
        ValueError::PopRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "pop requires a list",
            "Pass a list parameter to pop(items).",
            no_source_context,
        ),
        ValueError::PopRequiresNonEmptyList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "pop requires a non-empty list",
            "Pass a non-empty list parameter to pop(items).",
            no_source_context,
        ),
        ValueError::ShiftRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "shift requires a list",
            "Pass a list parameter to shift(items).",
            no_source_context,
        ),
        ValueError::ShiftRequiresNonEmptyList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "shift requires a non-empty list",
            "Pass a non-empty list parameter to shift(items).",
            no_source_context,
        ),
        ValueError::RemoveValueRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "removeValue requires a list as its first argument",
            "Pass a list parameter as the first argument to removeValue(items, value).",
            no_source_context,
        ),
        ValueError::RemoveValueNotFound => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "removeValue could not find a matching value",
            "Pass a value that is present in the list to removeValue(items, value).",
            no_source_context,
        ),
        ValueError::ReverseRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "reverse requires a list",
            "Pass a list parameter to reverse(items).",
            no_source_context,
        ),
        ValueError::ClearRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "clear requires a list",
            "Pass a list parameter to clear(items).",
            no_source_context,
        ),
        ValueError::RemoveAtRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "removeAt requires a list",
            "Pass a list parameter as the first argument to removeAt(items, index).",
            no_source_context,
        ),
        ValueError::FindRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "find requires a list",
            "Pass a list parameter as the first argument to find(items, value).",
            no_source_context,
        ),
        ValueError::FindLastRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "findLast requires a list",
            "Pass a list parameter as the first argument to findLast(items, value).",
            no_source_context,
        ),
        ValueError::ContainsRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "contains requires a list",
            "Pass a list parameter as the first argument to contains(items, value).",
            no_source_context,
        ),
        ValueError::SortRequiresList(name) => {
            let message = format!("{name} requires a list");
            let hint = format!("Pass a list parameter to {name}(items).");
            runtime_diagnostic_at(
                program,
                position.0,
                position.1,
                path,
                &message,
                &hint,
                no_source_context,
            )
        }
        ValueError::SortRequiresSupportedValues(name) => {
            let message = format!("{name} requires a list containing only numbers or only strings");
            let hint = "Pass a list containing only numbers or only strings, without mixing types.";
            runtime_diagnostic_at(
                program,
                position.0,
                position.1,
                path,
                &message,
                hint,
                no_source_context,
            )
        }
        ValueError::PushRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "push requires a list as its first argument",
            "Pass a list parameter as the first argument to push(items, value).",
            no_source_context,
        ),
        ValueError::UnshiftRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "unshift requires a list as its first argument",
            "Pass a list parameter as the first argument to unshift(items, value).",
            no_source_context,
        ),
        ValueError::InsertRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "insert requires a list as its first argument",
            "Pass a list parameter as the first argument to insert(items, index, value).",
            no_source_context,
        ),
        ValueError::IndexRequiresStringOrList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "indexing requires a string or list",
            "Index a string or list parameter or expression.",
            no_source_context,
        ),
        ValueError::IndexAssignmentRequiresList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "indexed assignment requires a list",
            "Only a list can be changed through an index.",
            no_source_context,
        ),
        ValueError::StringIndexRequiresInteger => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "string index requires an integer",
            "Use a numeric integer index.",
            no_source_context,
        ),
        ValueError::StringIndexOutOfRange => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "string index out of range",
            "String indices start at 0 and must be less than the string length.",
            no_source_context,
        ),
        ValueError::IndexRequiresInteger => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "list index requires an integer",
            "Use a numeric integer index.",
            no_source_context,
        ),
        ValueError::IndexOutOfRange => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "list index out of range",
            "List indices start at 0 and must be less than the list length.",
            no_source_context,
        ),
        ValueError::TrimRequiresString => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "trim requires a string",
            "Pass a string parameter or string expression to trim.",
            no_source_context,
        ),
        ValueError::NormalizeNfcRequiresString => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "normalizeNFC requires a string",
            "Pass a string parameter or string expression to normalizeNFC.",
            no_source_context,
        ),
        ValueError::ToNumberRequiresSupportedValue => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "toNumber requires a number or supported integer text",
            "Integer text must use ASCII digits, an optional leading sign, no leading zeros except 0, and at most 34 digits. Whitespace, decimals and exponents are not supported.",
            no_source_context,
        ),
        ValueError::ReplaceRequiresStrings => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "replace requires three strings",
            "Pass three string parameters or expressions to replace(text, old, new).",
            no_source_context,
        ),
        ValueError::ReplaceOldMustNotBeEmpty => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "replace old must not be empty",
            "Provide a nonempty string to replace. An empty replacement string deletes matches.",
            no_source_context,
        ),
        ValueError::SubstringRequiresString => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "substring requires a string",
            "Pass a string parameter or expression as the first argument.",
            no_source_context,
        ),
        ValueError::SubstringStartRequiresInteger => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "substring start requires an integer",
            "Pass an integer parameter or expression as the start index.",
            no_source_context,
        ),
        ValueError::SubstringEndRequiresInteger => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "substring end requires an integer",
            "Pass an integer parameter or expression as the end index.",
            no_source_context,
        ),
        ValueError::SubstringStartMustBeNonnegative => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "substring start must be nonnegative",
            "Indices are zero-based; start is included and must be at least zero.",
            no_source_context,
        ),
        ValueError::SubstringEndMustBeNonnegative => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "substring end must be nonnegative",
            "Indices are zero-based; end is excluded and must be at least zero.",
            no_source_context,
        ),
        ValueError::SliceRequiresStringOrList => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "slicing requires a string or list",
            "Slice a string or list parameter or expression.",
            no_source_context,
        ),
        ValueError::SliceStartRequiresInteger => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "slice start requires an integer",
            "Pass an integer parameter or expression as the slice start index.",
            no_source_context,
        ),
        ValueError::SliceEndRequiresInteger => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "slice end requires an integer",
            "Pass an integer parameter or expression as the slice end index.",
            no_source_context,
        ),
        ValueError::SliceStartMustBeNonnegative => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "slice start must be nonnegative",
            "Slice indices are zero-based and must be at least zero.",
            no_source_context,
        ),
        ValueError::SliceEndMustBeNonnegative => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "slice end must be nonnegative",
            "Slice indices are zero-based and must be at least zero.",
            no_source_context,
        ),
        ValueError::TextBuiltinRequiresStrings(name) => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            &format!("{name} requires two strings"),
            "Pass two string parameters or expressions to the text predicate or search.",
            no_source_context,
        ),
        ValueError::NotBoolean(name) => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            &format!("condition requires a boolean value: {name}"),
            "Use a boolean parameter value.",
            no_source_context,
        ),
        ValueError::IncompatibleComparison => runtime_diagnostic_at(
            program,
            position.0,
            position.1,
            path,
            "ordering comparisons require values of the same type",
            "Compare two numbers or two booleans.",
            no_source_context,
        ),
        ValueError::Execution(code, message) => (code, message),
    }
}

fn undefined_variable_diagnostic(
    name: String,
    program: &map::Program,
    row: usize,
    column: usize,
    path: &Path,
    variables: &HashMap<String, RuntimeValue>,
    no_source_context: bool,
    explicit_shared: bool,
    context: Option<&str>,
) -> (u8, String) {
    let mut hint = format!(
        "Assign {name} before reading it on this execution path, and check its spelling. A later or unreachable assignment does not initialize it."
    );
    if explicit_shared {
        hint.push_str(
            " This reference requires an initialized shared variable; a function parameter does not initialize it.",
        );
    }
    if let Some(context) = context {
        hint.push(' ');
        hint.push_str(context);
    }
    let candidates = suggestions::close_matches(&name, variables);
    if !candidates.is_empty() {
        hint.push_str(&format!(" Did you mean: {}?", candidates.join(", ")));
    }
    runtime_diagnostic_at(
        program,
        row,
        column,
        path,
        &format!("undefined variable: {name}"),
        &hint,
        no_source_context,
    )
}

fn explicit_shared_self_assignment(
    program: &map::Program,
    node: &map::BoxNode,
    name: &str,
) -> bool {
    let map::BoxKind::Instruction(
        Instruction::Assign(target, _, true, _)
        | Instruction::AssignCondition(target, _, true, _)
        | Instruction::CallAssign(target, _, _, true, _),
    ) = &node.kind
    else {
        return false;
    };
    if target != name {
        return false;
    }

    let Ok(left) = usize::try_from(node.left) else {
        return false;
    };
    let Ok(right) = usize::try_from(node.right) else {
        return false;
    };
    let Some(body_len) = right.checked_sub(left + 2) else {
        return false;
    };
    let Ok(row) = usize::try_from(node.row) else {
        return false;
    };
    let Some(source_line_index) = row.checked_add(1) else {
        return false;
    };
    let Some(line) = program.source_lines.get(source_line_index) else {
        return false;
    };
    let body: String = line.chars().skip(left + 1).take(body_len).collect();
    let Some((target, _)) = body.split_once('=') else {
        return false;
    };
    target
        .trim()
        .strip_prefix("web ")
        .or_else(|| target.trim().strip_prefix("🕸 "))
        == Some(name)
}

struct SpiderCam<'a> {
    output: &'a mut dyn Write,
    input: &'a mut dyn BufRead,
    step: bool,
    step_count: usize,
    display_mode_notice_pending: bool,
    safe_display_notice_pending: bool,
    safe_source_lines: Vec<String>,
}

impl SpiderCam<'_> {
    fn frame(
        &mut self,
        program: &map::Program,
        node: &map::BoxNode,
        caffeine: u32,
        variables: &HashMap<String, RuntimeValue>,
        function_name: Option<&str>,
    ) -> Result<(), (u8, String)> {
        self.step_count += 1;
        let row = node.row as usize + 2;
        let left = node.left as usize;
        let right = node.right as usize;
        let status = if function_name.is_none() && matches!(node.kind, map::BoxKind::End) {
            "finished"
        } else {
            "before"
        };
        let mut names: Vec<_> = variables.keys().collect();
        names.sort();
        let values = names
            .iter()
            .map(|name| {
                format!(
                    "{}={}",
                    safe_display(name),
                    safe_display(&variables[*name].display_text())
                )
            })
            .collect::<Vec<_>>()
            .join(", ");
        let mut frame = format!(
            "[SpiderCam step={} {status} line={row} offset={} caffeine={caffeine}]\n",
            self.step_count,
            left + 1
        );
        if let Some(function_name) = function_name {
            frame.push_str(&format!("function: {}\n", safe_display(function_name)));
        }
        if self.safe_display_notice_pending {
            frame.push_str(
                "[SpiderCam] Note: source characters are escaped for safe display; \
                 program output is unchanged and may contain terminal control characters.\n",
            );
            self.safe_display_notice_pending = false;
        }
        if self.display_mode_notice_pending {
            frame.push_str(
                "[SpiderCam] Note: display coordinates use experimental width data; \
                 terminal rendering may differ and source positions remain code-point based.\n",
            );
            self.display_mode_notice_pending = false;
        }
        frame.push_str(&format!("variables: {{{values}}}\n"));
        for (index, line) in program.source_lines.iter().enumerate() {
            let shown = if index + 1 == row {
                let mut marked = String::new();
                for (column, ch) in line.chars().enumerate() {
                    if column == left {
                        marked.push_str(">>");
                    }
                    marked.push(ch);
                    if column + 1 == right {
                        marked.push_str("<<");
                    }
                }
                safe_display(&marked)
            } else {
                self.safe_source_lines[index].clone()
            };
            frame.push_str(&format!("{:4} | {shown}\n", index + 1));
        }
        frame.push('\n');
        self.output
            .write_all(frame.as_bytes())
            .and_then(|_| self.output.flush())
            .map_err(|error| {
                (
                    1,
                    format!(
                        "SpiderCam output failed; some observation may already have been written: {error}"
                    ),
                )
            })
    }

    fn wait(&mut self) -> Result<(), (u8, String)> {
        loop {
            writeln!(self.output, "[SpiderCam] Enter: next box; q: stop")
                .and_then(|_| self.output.flush())
                .map_err(|error| (1, format!("SpiderCam control I/O failed: {error}")))?;
            let mut command = String::new();
            if self
                .input
                .read_line(&mut command)
                .map_err(|error| (1, format!("SpiderCam control I/O failed: {error}")))?
                == 0
            {
                return Err((130, "SpiderCam interrupted: end of control input".into()));
            }
            match command.trim_end_matches(['\r', '\n']) {
                "" => return Ok(()),
                "q" => return Err((130, "SpiderCam interrupted by user".into())),
                _ => writeln!(
                    self.output,
                    "[SpiderCam] Unknown command; press Enter or type q."
                )
                .and_then(|_| self.output.flush())
                .map_err(|error| (1, format!("SpiderCam control I/O failed: {error}")))?,
            }
        }
    }
}

fn write_chirp(stdout: &mut impl Write, value: &str, path: &Path) -> Result<(), (u8, String)> {
    writeln!(stdout, "{value}")
        .and_then(|_| stdout.flush())
        .map_err(|error| {
            (
                1,
                format!(
                    "{}: output failed; some output may already have been written: {}",
                    safe_display_path(path),
                    safe_display(&error.to_string())
                ),
            )
        })
}

struct ProgramInput<'a> {
    reader: &'a mut dyn BufRead,
    ended: bool,
}

impl ProgramInput<'_> {
    fn read_line(&mut self) -> Result<Option<String>, String> {
        if self.ended {
            return Ok(None);
        }
        let mut bytes = Vec::new();
        let mut terminated = false;
        loop {
            let buffer = self.reader.fill_buf().map_err(|error| error.to_string())?;
            if buffer.is_empty() {
                self.ended = true;
                break;
            }
            if let Some(index) = buffer.iter().position(|byte| matches!(byte, b'\n' | b'\r')) {
                bytes.extend_from_slice(&buffer[..index]);
                let delimiter = buffer[index];
                self.reader.consume(index + 1);
                if delimiter == b'\r' {
                    let has_lf = self
                        .reader
                        .fill_buf()
                        .map_err(|error| error.to_string())?
                        .first()
                        == Some(&b'\n');
                    if has_lf {
                        self.reader.consume(1);
                    }
                }
                terminated = true;
                break;
            }
            let length = buffer.len();
            bytes.extend_from_slice(buffer);
            self.reader.consume(length);
        }
        if bytes.is_empty() && !terminated {
            return Ok(None);
        }
        String::from_utf8(bytes)
            .map(Some)
            .map_err(|error| {
                format!(
                    "input is not valid UTF-8 at byte {}",
                    error.utf8_error().valid_up_to() + 1
                )
            })
    }
}

#[cfg(test)]
fn execute_with_camera(
    program: &map::Program,
    stdout: &mut impl Write,
    camera: Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
) -> Result<u32, (u8, String)> {
    let mut empty = io::empty();
    execute_with_input(program, stdout, camera, path, no_source_context, &mut empty)
}

fn execute_with_input(
    program: &map::Program,
    stdout: &mut impl Write,
    mut camera: Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    input_reader: &mut impl BufRead,
) -> Result<u32, (u8, String)> {
    let mut input = ProgramInput {
        reader: input_reader,
        ended: false,
    };
    let local_names = &program.local_names;
    let mut locals = HashMap::new();
    let mut variables = HashMap::new();
    let mut active_for_loops = ActiveForLoops::new();
    let mut active_each_loops = ActiveEachLoops::new();
    let mut current = program.start;
    let mut caffeine = program.caffeine;
    loop {
        for (name, snapshot, index) in active_each_loops.values() {
            locals.insert(name.clone(), snapshot[*index].clone());
        }
        let node = &program.nodes[current];
        if let Some(camera) = camera.as_deref_mut() {
            camera
                .frame(program, node, caffeine, &locals, None)
                .map_err(|(code, message)| {
                    (
                        code,
                        format!("{}: {}", safe_display_path(path), safe_display(&message)),
                    )
                })?;
            if camera.step && !matches!(node.kind, map::BoxKind::End) {
                camera.wait().map_err(|(code, message)| {
                    (
                        code,
                        format!("{}: {}", safe_display_path(path), safe_display(&message)),
                    )
                })?;
            }
        }
        match &node.kind {
            map::BoxKind::Start => {}
            map::BoxKind::End => break,
            map::BoxKind::Return(_) => {
                return Err((
                    2,
                    "return box cannot be used in the main execution map".into(),
                ));
            }
            map::BoxKind::If(condition) | map::BoxKind::While(condition) => {
                let selected = evaluate_condition_with_functions(
                    condition,
                    program,
                    &locals,
                    &mut variables,
                    &mut caffeine,
                    stdout,
                    &mut input,
                    &mut camera,
                    path,
                    no_source_context,
                    0,
                )
                .map_err(|error| {
                    undefined_diagnostic(error, program, node, path, &variables, no_source_context)
                })?;
                synchronize_main_locals(&mut locals, &variables, &local_names, &active_for_loops);
                if selected && matches!(node.kind, map::BoxKind::While(_)) {
                    if caffeine == 0 {
                        return Err(runtime_diagnostic(
                            program,
                            node,
                            path,
                            "caffeine exhausted before while body",
                            "Remaining caffeine: 0; this condition is true, but its body has not been entered. Review the loop condition and updates, or increase the initial [☕ = integer] within 0..10000 if more iterations are intended. All loops share the same supply.",
                            no_source_context,
                        ));
                    }
                    caffeine -= 1;
                }
                current = node.exits[usize::from(!selected)]
                    .ok_or((2, "invalid compiled branch".into()))?;
                continue;
            }
            map::BoxKind::For {
                variable,
                initial,
                condition,
                update,
            } => {
                if let Some((_, value)) = active_for_loops.get(&current) {
                    locals.insert(variable.clone(), value.clone());
                    let updated = evaluate_for_value_with_functions(
                        update,
                        program,
                        &locals,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(error, program, node, path, &locals, no_source_context)
                    })?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        local_names,
                        &active_for_loops,
                    );
                    if !for_control_values_have_same_type(value, &updated) {
                        return Err(runtime_diagnostic(
                            program,
                            node,
                            path,
                            "for control variable must be an integer",
                            "Use an integer initialization and update expression.",
                            no_source_context,
                        ));
                    }
                    active_for_loops.insert(current, (variable.clone(), updated));
                } else {
                    let initial_value = evaluate_for_value_with_functions(
                        initial,
                        program,
                        &locals,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(error, program, node, path, &locals, no_source_context)
                    })?;
                    if !is_supported_for_control_value(&initial_value) {
                        return Err(runtime_diagnostic(
                            program,
                            node,
                            path,
                            "for control variable must be an integer",
                            "Use an integer initialization and update expression.",
                            no_source_context,
                        ));
                    }
                    active_for_loops.insert(current, (variable.clone(), initial_value));
                }
                synchronize_main_locals(&mut locals, &variables, local_names, &active_for_loops);
                let selected = evaluate_condition_with_functions(
                    condition,
                    program,
                    &locals,
                    &mut variables,
                    &mut caffeine,
                    stdout,
                    &mut input,
                    &mut camera,
                    path,
                    no_source_context,
                    0,
                )
                .map_err(|error| {
                    undefined_diagnostic(error, program, node, path, &variables, no_source_context)
                })?;
                synchronize_main_locals(&mut locals, &variables, local_names, &active_for_loops);
                if selected {
                    if caffeine == 0 {
                        return Err(runtime_diagnostic(
                            program,
                            node,
                            path,
                            "caffeine exhausted before for body",
                            "Remaining caffeine: 0; this condition is true, but its body has not been entered.",
                            no_source_context,
                        ));
                    }
                    caffeine -= 1;
                } else {
                    active_for_loops.remove(&current);
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        local_names,
                        &active_for_loops,
                    );
                }
                current = node.exits[usize::from(!selected)]
                    .ok_or((2, "invalid compiled branch".into()))?;
                continue;
            }
            map::BoxKind::Each {
                variable,
                expression,
            } => {
                let selected = if let Some((_, snapshot, index)) = active_each_loops.get(&current) {
                    if let Some(next_index) =
                        index.checked_add(1).filter(|next| *next < snapshot.len())
                    {
                        if caffeine == 0 {
                            return Err(runtime_diagnostic(
                                program,
                                node,
                                path,
                                "caffeine exhausted before each body",
                                "Remaining caffeine: 0; a list element is available, but its body has not been entered.",
                                no_source_context,
                            ));
                        }
                        caffeine -= 1;
                        let value = snapshot[next_index].clone();
                        let snapshot = snapshot.clone();
                        active_each_loops.insert(current, (variable.clone(), snapshot, next_index));
                        active_for_loops.insert(current, (variable.clone(), value.clone()));
                        locals.insert(variable.clone(), value);
                        true
                    } else {
                        active_each_loops.remove(&current);
                        active_for_loops.remove(&current);
                        synchronize_main_locals(
                            &mut locals,
                            &variables,
                            local_names,
                            &active_for_loops,
                        );
                        false
                    }
                } else {
                    let value = evaluate_function_argument_expression(
                        expression,
                        program,
                        &locals,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            program,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        local_names,
                        &active_for_loops,
                    );
                    let RuntimeValue::List(list) = value else {
                        return Err(runtime_diagnostic(
                            program,
                            node,
                            path,
                            "each target must be a list",
                            "Use a list-valued expression; strings are not iterable.",
                            no_source_context,
                        ));
                    };
                    let snapshot = list.borrow().clone();
                    if snapshot.is_empty() {
                        false
                    } else {
                        if caffeine == 0 {
                            return Err(runtime_diagnostic(
                                program,
                                node,
                                path,
                                "caffeine exhausted before each body",
                                "Remaining caffeine: 0; a list element is available, but its body has not been entered.",
                                no_source_context,
                            ));
                        }
                        caffeine -= 1;
                        locals.insert(variable.clone(), snapshot[0].clone());
                        active_for_loops.insert(current, (variable.clone(), snapshot[0].clone()));
                        active_each_loops.insert(current, (variable.clone(), snapshot, 0));
                        true
                    }
                };
                current = node.exits[usize::from(!selected)]
                    .ok_or((2, "invalid compiled branch".into()))?;
                continue;
            }
            map::BoxKind::Eat {
                destination,
                shared,
            } => {
                let value = input.read_line().map_err(|message| {
                    runtime_diagnostic(
                        program,
                        node,
                        path,
                        &format!("input failed: {message}"),
                        "No input value was assigned.",
                        no_source_context,
                    )
                })?;
                let exit = if let Some(value) = value {
                    let value = RuntimeValue::String(value);
                    if *shared {
                        variables.insert(destination.clone(), value.clone());
                        if !local_names.contains(destination) {
                            locals.insert(destination.clone(), value);
                        }
                    } else if local_names.contains(destination) {
                        locals.insert(destination.clone(), value);
                    } else {
                        variables.insert(destination.clone(), value.clone());
                        locals.insert(destination.clone(), value);
                    }
                    0
                } else {
                    1
                };
                current = node.exits[exit].ok_or((2, "invalid compiled input branch".into()))?;
                continue;
            }
            map::BoxKind::Label(_) => {
                return Err((2, "invalid compiled label".into()));
            }
            map::BoxKind::Break {
                target: Some(target),
            } => {
                active_for_loops.remove(target);
                active_each_loops.remove(target);
                synchronize_main_locals(&mut locals, &variables, local_names, &active_for_loops);
                current = program.nodes[*target].exits[1]
                    .ok_or((2, "invalid compiled break target".into()))?;
                continue;
            }
            map::BoxKind::Continue {
                target: Some(target),
            } => {
                current = *target;
                continue;
            }
            map::BoxKind::Break { target: None } | map::BoxKind::Continue { target: None } => {
                return Err((2, "invalid compiled loop control".into()));
            }
            map::BoxKind::Instruction(instruction) => match instruction {
                Instruction::Assign(name, expression, shared, local) => {
                    let assignment_scope =
                        assignment_variables(name, *shared, *local, &locals, &variables);
                    let assignment_scope = assignment_scope.as_ref().unwrap_or(&locals);
                    let resolved = evaluate_function_argument_expression(
                        expression,
                        program,
                        assignment_scope,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            program,
                            node,
                            path,
                            &assignment_scope,
                            no_source_context,
                        )
                    })?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        &local_names,
                        &active_for_loops,
                    );
                    if *shared {
                        variables.insert(name.clone(), resolved.clone());
                        if !local_names.contains(name) {
                            locals.insert(name.clone(), resolved);
                        }
                    } else if *local || local_names.contains(name) {
                        locals.insert(name.clone(), resolved);
                    } else {
                        variables.insert(name.clone(), resolved.clone());
                        locals.insert(name.clone(), resolved);
                    }
                }
                Instruction::Evaluate(expression) => {
                    evaluate_function_argument_expression(
                        &expression,
                        program,
                        &locals,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            program,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        &local_names,
                        &active_for_loops,
                    );
                }
                Instruction::AssignCondition(name, condition, shared, local) => {
                    let assignment_scope =
                        assignment_variables(name, *shared, *local, &locals, &variables);
                    let assignment_scope = assignment_scope.as_ref().unwrap_or(&locals);
                    let value = evaluate_condition_with_functions(
                        &condition,
                        program,
                        &assignment_scope,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            program,
                            node,
                            path,
                            &assignment_scope,
                            no_source_context,
                        )
                    })?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        &local_names,
                        &active_for_loops,
                    );
                    let value = RuntimeValue::Boolean(value);
                    if *shared {
                        variables.insert(name.clone(), value.clone());
                        if !local_names.contains(name) {
                            locals.insert(name.clone(), value);
                        }
                    } else if *local || local_names.contains(name) {
                        locals.insert(name.clone(), value);
                    } else {
                        variables.insert(name.clone(), value.clone());
                        locals.insert(name.clone(), value);
                    }
                }
                Instruction::Call(function_name, expressions) => {
                    let arguments = evaluate_function_arguments(
                        expressions,
                        program,
                        &locals,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(error, program, node, path, &locals, no_source_context)
                    })?;
                    execute_function(
                        program,
                        function_name,
                        &arguments,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        1,
                    )?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        &local_names,
                        &active_for_loops,
                    );
                }
                Instruction::CallAssign(target, function_name, arguments, shared, local) => {
                    let assignment_scope =
                        assignment_variables(target, *shared, *local, &locals, &variables);
                    let assignment_scope = assignment_scope.as_ref().unwrap_or(&locals).clone();
                    let arguments = evaluate_function_arguments(
                        arguments,
                        program,
                        &assignment_scope,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            program,
                            node,
                            path,
                            &assignment_scope,
                            no_source_context,
                        )
                    })?;
                    let value = execute_function(
                        program,
                        function_name,
                        &arguments,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        1,
                    )?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        &local_names,
                        &active_for_loops,
                    );
                    if *shared {
                        variables.insert(target.clone(), value.clone());
                        if !local_names.contains(target) {
                            locals.insert(target.clone(), value);
                        }
                    } else if *local || local_names.contains(target) {
                        locals.insert(target.clone(), value);
                    } else {
                        variables.insert(target.clone(), value.clone());
                        locals.insert(target.clone(), value);
                    }
                }
                Instruction::ChirpCall(function_name, expressions) => {
                    let arguments = evaluate_function_arguments(
                        expressions,
                        program,
                        &locals,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(error, program, node, path, &locals, no_source_context)
                    })?;
                    let value = execute_function(
                        program,
                        function_name,
                        &arguments,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        1,
                    )?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        &local_names,
                        &active_for_loops,
                    );
                    write_chirp(stdout, &value.display_text(), path)?;
                }
                Instruction::ChirpText(text) => {
                    write_chirp(stdout, text, path)?;
                }
                Instruction::ChirpValue(value) => {
                    let value = evaluate_function_argument_expression(
                        &value,
                        program,
                        &locals,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            program,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        &local_names,
                        &active_for_loops,
                    );
                    write_chirp(stdout, &value.display_text(), path)?;
                }
                Instruction::ChirpCondition(condition) => {
                    let value = evaluate_condition_with_functions(
                        &condition,
                        program,
                        &locals,
                        &mut variables,
                        &mut caffeine,
                        stdout,
                        &mut input,
                        &mut camera,
                        path,
                        no_source_context,
                        0,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            program,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_main_locals(
                        &mut locals,
                        &variables,
                        &local_names,
                        &active_for_loops,
                    );
                    write_chirp(stdout, if value { "true" } else { "false" }, path)?;
                }
                Instruction::Eat(..) => unreachable!("input is a branching box"),
                Instruction::Else => {}
                Instruction::Break | Instruction::Continue => {
                    unreachable!("loop controls are compiled as dedicated map boxes")
                }
            },
        }
        current = node.exits[0].ok_or((2, "invalid compiled path".into()))?;
    }
    Ok(caffeine)
}

fn execute_function(
    program: &map::Program,
    name: &str,
    arguments: &[RuntimeValue],
    globals: &mut HashMap<String, RuntimeValue>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    input: &mut ProgramInput<'_>,
    camera: &mut Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<RuntimeValue, (u8, String)> {
    let function = program
        .functions
        .get(name)
        .ok_or((2, format!("undefined function: {name}")))?;
    if depth > MAX_FUNCTION_CALL_DEPTH {
        return Err((
            1,
            format!("function call depth exceeds {MAX_FUNCTION_CALL_DEPTH}"),
        ));
    }
    let execution_map = function.program.as_ref();
    let local_names = &execution_map.local_names;
    let automatic_local_names = &execution_map.automatic_local_names;
    let mut current = execution_map.start;
    let mut active_for_loops = ActiveForLoops::new();
    let mut active_each_loops = ActiveEachLoops::new();
    let mut variables = globals.clone();
    variables
        .retain(|name, _| !local_names.contains(name) && !automatic_local_names.contains(name));
    for (index, parameter) in function.parameters.iter().enumerate() {
        let value = match arguments.get(index) {
            Some(value) => value.clone(),
            None => evaluate_default_expression(
                parameter
                    .default
                    .as_ref()
                    .expect("validated calls provide every required function argument"),
                &variables,
                program,
                globals,
                caffeine,
                stdout,
                input,
                camera,
                path,
                no_source_context,
                depth,
            )
            .map_err(|error| {
                let default_position = parameter
                    .default_position
                    .expect("default values have a source position");
                let diagnostic_position =
                    if matches!(
                        parameter.default.as_ref(),
                        Some(DefaultExpression::FunctionCall(_))
                    ) && matches!(&error, ValueError::TextBuiltinRequiresStrings(_))
                    {
                        let node = &execution_map.nodes[execution_map.start];
                        (node.row as usize + 2, node.left as usize + 1)
                    } else {
                        default_position
                    };
                undefined_default_diagnostic(
                    error,
                    execution_map,
                    diagnostic_position,
                    path,
                    globals,
                    no_source_context,
                    name,
                    &parameter.name,
                )
            })?,
        };
        variables.insert(parameter.name.clone(), value);
    }
    loop {
        for (name, value) in active_for_loops.values() {
            variables.insert(name.clone(), value.clone());
        }
        for (name, snapshot, index) in active_each_loops.values() {
            variables.insert(name.clone(), snapshot[*index].clone());
        }
        let node = &execution_map.nodes[current];
        if let Some(camera) = camera.as_deref_mut() {
            camera
                .frame(execution_map, node, *caffeine, &variables, Some(name))
                .map_err(|(code, message)| {
                    (
                        code,
                        format!("{}: {}", safe_display_path(path), safe_display(&message)),
                    )
                })?;
            if camera.step && !matches!(node.kind, map::BoxKind::End) {
                camera.wait().map_err(|(code, message)| {
                    (
                        code,
                        format!("{}: {}", safe_display_path(path), safe_display(&message)),
                    )
                })?;
            }
        }
        match &node.kind {
            map::BoxKind::Start => {}
            map::BoxKind::Return(value) => {
                if matches!(value, map::ReturnValue::Void) {
                    return Ok(RuntimeValue::Void);
                }
                return evaluate_return_value(
                    value,
                    program,
                    &variables,
                    globals,
                    caffeine,
                    stdout,
                    input,
                    camera,
                    path,
                    no_source_context,
                    depth,
                )
                .map_err(|error| {
                    undefined_diagnostic(
                        error,
                        execution_map,
                        node,
                        path,
                        &variables,
                        no_source_context,
                    )
                });
            }
            map::BoxKind::End => {
                if !function.returns {
                    return Ok(RuntimeValue::Void);
                }
                return Err(runtime_diagnostic(
                    execution_map,
                    node,
                    path,
                    "numeric function reached [end] without returning a value",
                    "",
                    no_source_context,
                ));
            }
            map::BoxKind::If(condition) | map::BoxKind::While(condition) => {
                let selected = evaluate_condition_with_functions(
                    condition,
                    program,
                    &variables,
                    globals,
                    caffeine,
                    stdout,
                    input,
                    camera,
                    path,
                    no_source_context,
                    depth,
                )
                .map_err(|error| {
                    undefined_diagnostic(
                        error,
                        execution_map,
                        node,
                        path,
                        &variables,
                        no_source_context,
                    )
                })?;
                synchronize_function_globals(
                    &mut variables,
                    globals,
                    program,
                    function,
                    execution_map,
                );
                if selected && matches!(node.kind, map::BoxKind::While(_)) {
                    if *caffeine == 0 {
                        return Err(runtime_diagnostic(
                            execution_map,
                            node,
                            path,
                            "caffeine exhausted before while body",
                            "Remaining caffeine: 0; this condition is true, but its body has not been entered.",
                            no_source_context,
                        ));
                    }
                    *caffeine -= 1;
                }
                current = node.exits[usize::from(!selected)]
                    .ok_or((2, "invalid compiled branch".into()))?;
                continue;
            }
            map::BoxKind::For {
                variable,
                initial,
                condition,
                update,
            } => {
                if let Some((_, value)) = active_for_loops.get(&current) {
                    variables.insert(variable.clone(), value.clone());
                    let updated = evaluate_for_value_with_functions(
                        update,
                        program,
                        &variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    for (name, value) in active_for_loops.values() {
                        variables.insert(name.clone(), value.clone());
                    }
                    if !for_control_values_have_same_type(value, &updated) {
                        return Err(runtime_diagnostic(
                            execution_map,
                            node,
                            path,
                            "for control variable must be an integer",
                            "Use an integer initialization and update expression.",
                            no_source_context,
                        ));
                    }
                    active_for_loops.insert(current, (variable.clone(), updated));
                    variables.insert(variable.clone(), active_for_loops[&current].1.clone());
                } else {
                    let initial_value = evaluate_for_value_with_functions(
                        initial,
                        program,
                        &variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    for (name, value) in active_for_loops.values() {
                        variables.insert(name.clone(), value.clone());
                    }
                    if !is_supported_for_control_value(&initial_value) {
                        return Err(runtime_diagnostic(
                            execution_map,
                            node,
                            path,
                            "for control variable must be an integer",
                            "Use an integer initialization and update expression.",
                            no_source_context,
                        ));
                    }
                    active_for_loops.insert(current, (variable.clone(), initial_value.clone()));
                    variables.insert(variable.clone(), initial_value);
                }
                let selected = evaluate_condition_with_functions(
                    condition,
                    program,
                    &variables,
                    globals,
                    caffeine,
                    stdout,
                    input,
                    camera,
                    path,
                    no_source_context,
                    depth,
                )
                .map_err(|error| {
                    undefined_diagnostic(
                        error,
                        execution_map,
                        node,
                        path,
                        &variables,
                        no_source_context,
                    )
                })?;
                synchronize_function_globals(
                    &mut variables,
                    globals,
                    program,
                    function,
                    execution_map,
                );
                for (name, value) in active_for_loops.values() {
                    variables.insert(name.clone(), value.clone());
                }
                if selected {
                    if *caffeine == 0 {
                        return Err(runtime_diagnostic(
                            execution_map,
                            node,
                            path,
                            "caffeine exhausted before for body",
                            "Remaining caffeine: 0; this condition is true, but its body has not been entered.",
                            no_source_context,
                        ));
                    }
                    *caffeine -= 1;
                } else {
                    active_for_loops.remove(&current);
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    for (name, value) in active_for_loops.values() {
                        variables.insert(name.clone(), value.clone());
                    }
                }
                current = node.exits[usize::from(!selected)]
                    .ok_or((2, "invalid compiled branch".into()))?;
                continue;
            }
            map::BoxKind::Each {
                variable,
                expression,
            } => {
                let selected = if let Some((_, snapshot, index)) = active_each_loops.get(&current) {
                    if let Some(next_index) =
                        index.checked_add(1).filter(|next| *next < snapshot.len())
                    {
                        if *caffeine == 0 {
                            return Err(runtime_diagnostic(
                                execution_map,
                                node,
                                path,
                                "caffeine exhausted before each body",
                                "Remaining caffeine: 0; a list element is available, but its body has not been entered.",
                                no_source_context,
                            ));
                        }
                        *caffeine -= 1;
                        let value = snapshot[next_index].clone();
                        let snapshot = snapshot.clone();
                        active_each_loops.insert(current, (variable.clone(), snapshot, next_index));
                        active_for_loops.insert(current, (variable.clone(), value.clone()));
                        variables.insert(variable.clone(), value);
                        true
                    } else {
                        active_each_loops.remove(&current);
                        active_for_loops.remove(&current);
                        synchronize_function_globals(
                            &mut variables,
                            globals,
                            program,
                            function,
                            execution_map,
                        );
                        for (name, value) in active_for_loops.values() {
                            variables.insert(name.clone(), value.clone());
                        }
                        for (name, snapshot, index) in active_each_loops.values() {
                            variables.insert(name.clone(), snapshot[*index].clone());
                        }
                        false
                    }
                } else {
                    let value = evaluate_function_argument_expression(
                        expression,
                        program,
                        &variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    for (name, value) in active_for_loops.values() {
                        variables.insert(name.clone(), value.clone());
                    }
                    for (name, snapshot, index) in active_each_loops.values() {
                        variables.insert(name.clone(), snapshot[*index].clone());
                    }
                    let RuntimeValue::List(list) = value else {
                        return Err(runtime_diagnostic(
                            execution_map,
                            node,
                            path,
                            "each target must be a list",
                            "Use a list-valued expression; strings are not iterable.",
                            no_source_context,
                        ));
                    };
                    let snapshot = list.borrow().clone();
                    if snapshot.is_empty() {
                        false
                    } else {
                        if *caffeine == 0 {
                            return Err(runtime_diagnostic(
                                execution_map,
                                node,
                                path,
                                "caffeine exhausted before each body",
                                "Remaining caffeine: 0; a list element is available, but its body has not been entered.",
                                no_source_context,
                            ));
                        }
                        *caffeine -= 1;
                        variables.insert(variable.clone(), snapshot[0].clone());
                        active_for_loops.insert(current, (variable.clone(), snapshot[0].clone()));
                        active_each_loops.insert(current, (variable.clone(), snapshot, 0));
                        true
                    }
                };
                current = node.exits[usize::from(!selected)]
                    .ok_or((2, "invalid compiled branch".into()))?;
                continue;
            }
            map::BoxKind::Eat {
                destination,
                shared,
            } => {
                let value = input.read_line().map_err(|message| {
                    runtime_diagnostic(
                        execution_map,
                        node,
                        path,
                        &format!("input failed: {message}"),
                        "No input value was assigned.",
                        no_source_context,
                    )
                })?;
                let exit = if let Some(value) = value {
                    assign_function_value(
                        destination,
                        *shared,
                        RuntimeValue::String(value),
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    0
                } else {
                    1
                };
                current = node.exits[exit].ok_or((2, "invalid compiled input branch".into()))?;
                continue;
            }
            map::BoxKind::Label(_) => {
                return Err((2, "invalid compiled label".into()));
            }
            map::BoxKind::Break {
                target: Some(target),
            } => {
                active_for_loops.remove(target);
                active_each_loops.remove(target);
                synchronize_function_globals(
                    &mut variables,
                    globals,
                    program,
                    function,
                    execution_map,
                );
                for (name, value) in active_for_loops.values() {
                    variables.insert(name.clone(), value.clone());
                }
                for (name, snapshot, index) in active_each_loops.values() {
                    variables.insert(name.clone(), snapshot[*index].clone());
                }
                current = execution_map.nodes[*target].exits[1]
                    .ok_or((2, "invalid compiled break target".into()))?;
                continue;
            }
            map::BoxKind::Continue {
                target: Some(target),
            } => {
                current = *target;
                continue;
            }
            map::BoxKind::Break { target: None } | map::BoxKind::Continue { target: None } => {
                return Err((2, "invalid compiled loop control".into()));
            }
            map::BoxKind::Instruction(instruction) => match instruction {
                Instruction::Assign(target, expression, shared, local) => {
                    let assignment_scope =
                        assignment_variables(target, *shared, *local, &variables, globals);
                    let assignment_scope = assignment_scope.as_ref().unwrap_or(&variables);
                    let value = evaluate_function_argument_expression(
                        expression,
                        program,
                        assignment_scope,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    assign_function_value(
                        target,
                        *shared,
                        value,
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                }
                Instruction::Evaluate(expression) => {
                    evaluate_function_argument_expression(
                        expression,
                        program,
                        &variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                }
                Instruction::AssignCondition(target, condition, shared, local) => {
                    let value = evaluate_function_condition_assignment(
                        target,
                        *shared,
                        *local,
                        condition,
                        program,
                        &variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    assign_function_value(
                        target,
                        *shared,
                        RuntimeValue::Boolean(value),
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                }
                Instruction::Call(function_name, expressions) => {
                    let arguments = evaluate_function_arguments(
                        expressions,
                        program,
                        &variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    if depth >= MAX_FUNCTION_CALL_DEPTH {
                        return Err(function_call_depth_diagnostic(
                            execution_map,
                            node,
                            path,
                            no_source_context,
                        ));
                    }
                    execute_function(
                        program,
                        function_name,
                        &arguments,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth + 1,
                    )?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                }
                Instruction::CallAssign(target, function_name, expressions, shared, local) => {
                    let assignment_scope =
                        assignment_variables(target, *shared, *local, &variables, globals);
                    let assignment_scope = assignment_scope.as_ref().unwrap_or(&variables).clone();
                    let arguments = evaluate_function_arguments(
                        expressions,
                        program,
                        &assignment_scope,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &assignment_scope,
                            no_source_context,
                        )
                    })?;
                    if depth >= MAX_FUNCTION_CALL_DEPTH {
                        return Err(function_call_depth_diagnostic(
                            execution_map,
                            node,
                            path,
                            no_source_context,
                        ));
                    }
                    let value = execute_function(
                        program,
                        function_name,
                        &arguments,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth + 1,
                    )?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    assign_function_value(
                        target,
                        *shared,
                        value,
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                }
                Instruction::ChirpCall(function_name, expressions) => {
                    let arguments = evaluate_function_arguments(
                        expressions,
                        program,
                        &variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    if depth >= MAX_FUNCTION_CALL_DEPTH {
                        return Err(function_call_depth_diagnostic(
                            execution_map,
                            node,
                            path,
                            no_source_context,
                        ));
                    }
                    let value = execute_function(
                        program,
                        function_name,
                        &arguments,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth + 1,
                    )?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    write_chirp(stdout, &value.display_text(), path)?;
                }
                Instruction::ChirpText(text) => write_chirp(stdout, text, path)?,
                Instruction::ChirpValue(value) => {
                    let value = evaluate_function_argument_expression(
                        value,
                        program,
                        &variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    write_chirp(stdout, &value.display_text(), path)?;
                }
                Instruction::ChirpCondition(condition) => {
                    let value = evaluate_condition_with_functions(
                        condition,
                        program,
                        &variables,
                        globals,
                        caffeine,
                        stdout,
                        input,
                        camera,
                        path,
                        no_source_context,
                        depth,
                    )
                    .map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    synchronize_function_globals(
                        &mut variables,
                        globals,
                        program,
                        function,
                        execution_map,
                    );
                    write_chirp(stdout, if value { "true" } else { "false" }, path)?;
                }
                Instruction::Eat(..) => unreachable!("input is a branching box"),
                Instruction::Else => {}
                Instruction::Break | Instruction::Continue => {
                    unreachable!("loop controls are compiled as dedicated map boxes")
                }
            },
        }
        current = node.exits[0].ok_or((2, "invalid compiled path".into()))?;
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(CliError::Message(code, message)) => {
            if report_cli_error(&mut io::stderr().lock(), &message).is_err() {
                ExitCode::from(1)
            } else {
                ExitCode::from(code)
            }
        }
        Err(CliError::Reported(code)) => ExitCode::from(code),
    }
}

fn report_cli_error(stderr: &mut impl Write, message: &str) -> io::Result<()> {
    writeln!(stderr, "{message}")?;
    stderr.flush()
}

#[cfg(test)]
mod tests {
    use super::{
        CliError, DIAGNOSTIC_SOURCE_LINE_MAX_BYTES, Expression, Instruction, Value, add_decimal,
        bounded_marked_line, bounded_safe_marked_line, compile_with_warnings, map,
        render_diagnostic, report_compile_diagnostics, safe_display, safe_display_path,
        write_warnings,
    };
    use std::cell::Cell;
    use std::io::{self, Write};
    #[cfg(unix)]
    use std::os::unix::ffi::OsStrExt;
    use std::path::Path;

    fn test_segments(text: &str, wide_character: Option<char>) -> Vec<(usize, usize, u8)> {
        text.char_indices()
            .map(|(start, character)| {
                (
                    start,
                    start + character.len_utf8(),
                    if Some(character) == wide_character {
                        2
                    } else {
                        1
                    },
                )
            })
            .collect()
    }

    fn each_source(caffeine: u32, setup: &str, target: &str, body: &str, after: &str) -> String {
        let each_box = format!("[each item in {target}]");
        let first = format!("[start]→{setup}{each_box}─[true]→{body}┘");
        let each_column = first[..first.find(&each_box).unwrap()].chars().count();
        let return_column = first.chars().position(|ch| ch == '┘').unwrap();
        let top = format!(
            "{}┌{}┐",
            " ".repeat(each_column),
            "─".repeat(return_column - each_column - 1)
        );
        let return_stem = format!(
            "{}↓{}│",
            " ".repeat(each_column),
            " ".repeat(return_column - each_column - 1)
        );
        let indent = " ".repeat(each_column);
        format!(
            "[☕ = {caffeine}]\n{top}\n{return_stem}\n{first}\n{indent}│\n{indent}[false]\n{indent}↓\n{indent}{after}",
        )
    }

    #[test]
    fn loop_controls_keep_loop_specific_updates_and_caffeine_accounting() {
        for (source, expected, remaining_caffeine) in [
            (include_str!("../tests/fixtures/break_while.dso"), "1\n", 1),
            (include_str!("../tests/fixtures/break_for.dso"), "4\n", 1),
            (include_str!("../tests/fixtures/break_each.dso"), "1\n", 1),
            (
                include_str!("../tests/fixtures/continue_while.dso"),
                "0\n1\n2\n",
                0,
            ),
            (
                include_str!("../tests/fixtures/continue_for.dso"),
                "0\n1\n2\n",
                0,
            ),
            (
                include_str!("../tests/fixtures/continue_each.dso"),
                "1\n2\n3\n",
                0,
            ),
            (
                include_str!("../tests/fixtures/break_nested.dso"),
                "inner-exit\n",
                2,
            ),
            (
                include_str!("../tests/fixtures/continue_nested.dso"),
                "inner\ninner\ninner-exit\n",
                2,
            ),
            (
                include_str!("../tests/fixtures/function_break_inside_loop.dso"),
                "7\n",
                0,
            ),
            (
                include_str!("../tests/fixtures/function_continue_inside_loop.dso"),
                "0\n1\n2\n",
                0,
            ),
        ] {
            let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
            let mut output = Vec::new();
            let caffeine = super::execute_with_camera(
                &program,
                &mut output,
                None,
                Path::new("<source>"),
                true,
            )
            .unwrap();
            assert_eq!(output, expected.as_bytes());
            assert_eq!(caffeine, remaining_caffeine);
        }

        let nested = super::compile_with_options(
            include_str!("../tests/fixtures/break_nested.dso"),
            &mut Vec::new(),
            None,
            true,
        )
        .unwrap();
        let nested_target_is_for = nested.nodes.iter().any(|node| {
            matches!(
                &node.kind,
                map::BoxKind::Break {
                    target: Some(target)
                } if matches!(&nested.nodes[*target].kind, map::BoxKind::For { .. })
            )
        });
        assert!(nested_target_is_for);

        let nested_continue = super::compile_with_options(
            include_str!("../tests/fixtures/continue_nested.dso"),
            &mut Vec::new(),
            None,
            true,
        )
        .unwrap();
        assert!(nested_continue.nodes.iter().any(|node| {
            matches!(
                &node.kind,
                map::BoxKind::Continue {
                    target: Some(target)
                } if matches!(&nested_continue.nodes[*target].kind, map::BoxKind::For { .. })
            )
        }));
    }

    #[test]
    fn loop_controls_are_rejected_outside_main_and_function_loops() {
        for (source, keyword) in [
            (
                include_str!("../tests/fixtures/break_outside_loop.dso"),
                "break",
            ),
            (
                include_str!("../tests/fixtures/continue_outside_loop.dso"),
                "continue",
            ),
            (
                include_str!("../tests/fixtures/function_break_outside_loop.dso"),
                "break",
            ),
        ] {
            let error = super::compile_with_options(source, &mut Vec::new(), None, true)
                .err()
                .unwrap();
            assert!(
                format!("{error:?}").contains(&format!("{keyword} is only valid inside a loop"))
            );
        }
    }

    #[test]
    fn cli_error_reporting_checks_write_and_flush() {
        struct FailingWriter {
            bytes: Vec<u8>,
            fail_on_flush: bool,
        }

        impl Write for FailingWriter {
            fn write(&mut self, data: &[u8]) -> io::Result<usize> {
                if !self.fail_on_flush {
                    self.bytes.extend_from_slice(&data[..data.len().min(4)]);
                    return Err(io::Error::other("write failed"));
                }
                self.bytes.extend_from_slice(data);
                Ok(data.len())
            }

            fn flush(&mut self) -> io::Result<()> {
                if self.fail_on_flush {
                    Err(io::Error::other("flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        for fail_on_flush in [false, true] {
            let mut output = FailingWriter {
                bytes: Vec::new(),
                fail_on_flush,
            };
            let error = super::report_cli_error(&mut output, "failure").unwrap_err();
            assert_eq!(
                error.to_string(),
                if fail_on_flush {
                    "flush failed"
                } else {
                    "write failed"
                }
            );
            assert_eq!(
                output.bytes,
                if fail_on_flush {
                    b"failure\n".as_slice()
                } else {
                    b"fail".as_slice()
                }
            );
        }
    }

    #[test]
    fn warning_output_stops_on_write_or_flush_failure() {
        struct FailOnce {
            bytes: Vec<u8>,
            fail_flush: bool,
        }
        impl Write for FailOnce {
            fn write(&mut self, data: &[u8]) -> io::Result<usize> {
                if !self.fail_flush {
                    let count = data.len().min(3);
                    if !self.bytes.is_empty() {
                        return Err(io::Error::other("write failed"));
                    }
                    self.bytes.extend_from_slice(&data[..count]);
                    return Ok(count);
                }
                self.bytes.extend_from_slice(data);
                Ok(data.len())
            }
            fn flush(&mut self) -> io::Result<()> {
                if self.fail_flush {
                    Err(io::Error::other("flush failed"))
                } else {
                    Ok(())
                }
            }
        }
        for fail_flush in [false, true] {
            let produced = Cell::new(0);
            let diagnostics = ["first", "second"].into_iter().map(|message| {
                produced.set(produced.get() + 1);
                message.to_owned()
            });
            let mut output = FailOnce {
                bytes: Vec::new(),
                fail_flush,
            };
            let error = write_warnings(&mut output, diagnostics).unwrap_err();
            assert_eq!(
                error.to_string(),
                if fail_flush {
                    "flush failed"
                } else {
                    "write failed"
                }
            );
            assert_eq!(produced.get(), 1);
            assert_eq!(
                output.bytes,
                if fail_flush {
                    b"first\n".as_slice()
                } else {
                    b"fir".as_slice()
                }
            );
        }
    }

    #[test]
    fn missing_final_newline_preserves_execution_and_marks_incomplete_box_at_eof() {
        let valid = "[☕ = 0]\n[start]→[chirp(\"done\")]→[end]";
        let mut outputs = Vec::new();
        for ending in ["", "\n"] {
            let program =
                compile_with_warnings(&format!("{valid}{ending}"), &mut Vec::new()).unwrap();
            let mut output = Vec::new();
            assert_eq!(super::execute(&program, &mut output), Ok(0));
            outputs.push(output);
        }
        assert_eq!(outputs, [b"done\n".to_vec(), b"done\n".to_vec()]);

        let invalid = "[☕ = 0]\n[start]→[";
        for ending in ["", "\n"] {
            let error = match compile_with_warnings(&format!("{invalid}{ending}"), &mut Vec::new())
            {
                Err(error) => error,
                Ok(_) => panic!("incomplete box unexpectedly compiled"),
            };
            let super::CompileError::Map(map::MapError::Connections(diagnostics)) = error else {
                panic!("expected an incomplete-box diagnostic");
            };
            assert_eq!(diagnostics.len(), 1);
            let diagnostic = &diagnostics[0];
            assert_eq!((diagnostic.row, diagnostic.column), (2, 9));
            let rendered = render_diagnostic(
                Path::new("source.dso"),
                diagnostic.row,
                diagnostic.column,
                Some("[start]→["),
                "error",
                &diagnostic.message,
                &diagnostic.hint,
            );
            assert!(
                rendered.contains("  2 | [raw] \"[start]→>>[<<\""),
                "{rendered}"
            );
        }
    }

    #[test]
    fn compile_diagnostics_stream_in_order_and_stop_on_write_or_flush_failure() {
        struct LimitedWriter {
            bytes: Vec<u8>,
            remaining: usize,
            fail_flush: bool,
        }

        impl Write for LimitedWriter {
            fn write(&mut self, data: &[u8]) -> io::Result<usize> {
                if self.remaining == 0 {
                    return Err(io::Error::other("write failed"));
                }
                let count = data.len().min(self.remaining);
                self.bytes.extend_from_slice(&data[..count]);
                self.remaining -= count;
                Ok(count)
            }

            fn flush(&mut self) -> io::Result<()> {
                if self.fail_flush {
                    Err(io::Error::other("flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        let produced = Cell::new(0);
        let diagnostics = || {
            ["first", "second", "third"].into_iter().map(|message| {
                produced.set(produced.get() + 1);
                message.to_owned()
            })
        };
        let mut output = Vec::new();
        assert!(matches!(
            report_compile_diagnostics(&mut output, diagnostics()),
            CliError::Reported(2)
        ));
        assert_eq!(output, b"first\nsecond\nthird\n");
        assert_eq!(produced.get(), 3);

        produced.set(0);
        let mut output = LimitedWriter {
            bytes: Vec::new(),
            remaining: 8,
            fail_flush: false,
        };
        assert!(matches!(
            report_compile_diagnostics(&mut output, diagnostics()),
            CliError::Reported(1)
        ));
        assert_eq!(output.bytes, b"first\nse");
        assert_eq!(produced.get(), 2);

        produced.set(0);
        let mut output = LimitedWriter {
            bytes: Vec::new(),
            remaining: usize::MAX,
            fail_flush: true,
        };
        assert!(matches!(
            report_compile_diagnostics(&mut output, diagnostics()),
            CliError::Reported(1)
        ));
        assert_eq!(output.bytes, b"first\n");
        assert_eq!(produced.get(), 1);
    }

    #[test]
    fn diagnostic_marks_code_points_and_out_of_range_columns() {
        let line = "a☕e\u{301}🕷z";
        for (column, marked) in [
            (0, "a☕e\u{301}🕷z>><<"),
            (1, ">>a<<☕e\u{301}🕷z"),
            (2, "a>>☕<<e\u{301}🕷z"),
            (3, "a☕>>e<<\u{301}🕷z"),
            (4, "a☕e>>\u{301}<<🕷z"),
            (5, "a☕e\u{301}>>🕷<<z"),
            (6, "a☕e\u{301}🕷>>z<<"),
            (7, "a☕e\u{301}🕷z>><<"),
            (20, "a☕e\u{301}🕷z>><<"),
        ] {
            let result = render_diagnostic(
                Path::new("source.dso"),
                2,
                column,
                Some(line),
                "error",
                "bad",
                "hint",
            );
            let expected = format!(
                "{}:2:{column}: error: {}\n  location: line 2, column {column} (code-point offset, not display cells)\n  2 | {}\n  hint: {}",
                safe_display("source.dso"),
                safe_display("bad"),
                safe_display(marked),
                safe_display("hint")
            );
            assert_eq!(result, expected, "column {column}");
        }
        let empty = render_diagnostic(Path::new("source.dso"), 1, 1, Some(""), "error", "bad", "");
        let balanced = "a".repeat(300) + "x" + &"b".repeat(300);
        assert_eq!(
            bounded_marked_line(&balanced, 301),
            format!(
                "{}>>x<<{} [truncated: left]",
                "a".repeat(189),
                "b".repeat(300)
            ),
        );
        let left_only = "a".repeat(600) + "x";
        assert_eq!(
            bounded_marked_line(&left_only, 601),
            format!("{}>>x<< [truncated: left]", "a".repeat(489)),
        );
        let long = "a".repeat(600);
        let bounded = bounded_safe_marked_line(&long, 301).unwrap();
        assert!(bounded.len() <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert!(bounded.contains(">>a<<"));
        assert!(bounded.contains("[truncated:"));
        let eof_line = format!("[start]{}[", " ".repeat(600));
        let eof_marked = bounded_safe_marked_line(&eof_line, eof_line.chars().count() + 1).unwrap();
        assert_eq!(eof_marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert!(eof_marked.starts_with("[raw] \""));
        assert!(
            eof_marked.ends_with("[>><< [truncated: left]\""),
            "{eof_marked:?}"
        );
        assert!(empty.ends_with(&format!("  1 | {}", safe_display(">><<"))));
        assert!(!empty.contains("hint:"));
    }

    #[test]
    fn diagnostic_omits_overlong_combining_cluster_instead_of_splitting_it() {
        let cluster = format!("a{}", "\u{0301}".repeat(300));
        let rendered = render_diagnostic(
            Path::new("source.dso"),
            1,
            1,
            Some(&cluster),
            "error",
            "bad",
            "",
        );
        assert!(rendered.contains("location: line 1, column 1"));
        assert!(rendered.contains("source context omitted: cannot safely bound this line"));
        assert!(!rendered.contains("\n  1 | "));
    }

    #[test]
    fn safe_marked_line_omits_long_combining_cluster_in_context() {
        let cluster = format!("e{}", "\u{0301}".repeat(300));
        assert_eq!(cluster.len(), 601);
        let left_line = format!("{}{}x", "a".repeat(300), cluster);
        let left_full = format!("[raw] \"{}{}>>x<<\"", "a".repeat(300), cluster);
        assert!(left_full.len() > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert!(bounded_safe_marked_line(&left_line, left_line.chars().count()).is_none());

        let right_line = format!("x{}{}", cluster, "b".repeat(300));
        let right_full = format!("[raw] \">>x<<{}{}\"", cluster, "b".repeat(300));
        assert!(right_full.len() > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert!(bounded_safe_marked_line(&right_line, 1).is_none());
    }

    #[test]
    fn safe_marked_line_escaped_boundaries_are_511_512_and_513_bytes() {
        for (expected_size, padding) in [(511, 496), (512, 497)] {
            let line = format!("{}{}x", "\"", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            assert_eq!(
                marked,
                format!("[raw] \"\\\"{}>>x<<\"", "a".repeat(padding))
            );
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let line = format!("{}\"x", "a".repeat(498));
        let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
        let expected = format!("[raw] \"{}\\\">>x<< [truncated: left]\"", "a".repeat(479));
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_escaped_target_boundaries_are_511_512_and_513_bytes() {
        let marker = ">>\\u{0009}<<";
        for (expected_size, padding) in [(511, 487), (512, 488)] {
            let line = format!("{}\t", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[escaped] \"{}{}\"", "a".repeat(padding), marker);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let line = format!("{}\t", "a".repeat(489));
        let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
        let expected = format!(
            "[escaped] \"{}{} [truncated: left]\"",
            "a".repeat(470),
            marker
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_eof_after_escaped_context_boundaries() {
        for (expected_size, padding) in [(511, 487), (512, 488)] {
            let line = format!("{}\t", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
            let expected = format!("[escaped] \"{}\\u{{0009}}>><<\"", "a".repeat(padding));
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let line = format!("{}\t", "a".repeat(489));
        let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
        let full = format!("[escaped] \"{}\\u{{0009}}>><<\"", "a".repeat(489));
        assert_eq!(full.len(), 513);
        let expected = format!(
            "[escaped] \"{}\\u{{0009}}>><< [truncated: left]\"",
            "a".repeat(470)
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_eof_after_quote_and_backslash_boundaries() {
        let escaped_tail = "\\\"\\\\";
        for (expected_size, padding) in [(511, 495), (512, 496)] {
            let line = format!("{}\"\\", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
            let expected = format!("[raw] \"{}{}>><<\"", "a".repeat(padding), escaped_tail);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let line = format!("{}\"\\", "a".repeat(497));
        let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
        let full = format!("[raw] \"{}{}>><<\"", "a".repeat(497), escaped_tail);
        assert_eq!(full.len(), 513);
        let expected = format!(
            "[raw] \"{}{}>><< [truncated: left]\"",
            "a".repeat(478),
            escaped_tail
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_multibyte_boundaries_never_truncates_unsafely() {
        for (expected_size, padding) in [(511, 495), (512, 496)] {
            let line = format!("{}漢x", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[raw] \"{}漢>>x<<\"", "a".repeat(padding));
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}漢x", "a".repeat(497));
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_combines_multibyte_and_escaped_boundaries() {
        for (expected_size, padding) in [(511, 491), (512, 492)] {
            let line = format!("{}漢\"\\x", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[raw] \"{}漢\\\"\\\\>>x<<\"", "a".repeat(padding));
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}漢\"\\x", "a".repeat(493));
        let full = format!("[raw] \"{}漢\\\"\\\\>>x<<\"", "a".repeat(493));
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_multibyte_with_escaped_tab_boundaries() {
        let marker = ">>\\u{0009}<<";
        for (expected_size, padding) in [(511, 484), (512, 485)] {
            let line = format!("{}漢\t", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[escaped] \"{}漢{}\"", "a".repeat(padding), marker);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}漢\t", "a".repeat(486));
        let full = format!("[escaped] \"{}漢{}\"", "a".repeat(486), marker);
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_combining_cluster_with_escaped_quote_backslash_boundaries() {
        let cluster = "e\u{0301}";
        for (expected_size, padding) in [(511, 491), (512, 492)] {
            let line = format!("{}{}\"\\x", "a".repeat(padding), cluster);
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[raw] \"{}{}\\\"\\\\>>x<<\"", "a".repeat(padding), cluster);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}{}\"\\x", "a".repeat(493), cluster);
        let full = format!("[raw] \"{}{}\\\"\\\\>>x<<\"", "a".repeat(493), cluster);
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_combining_cluster_with_escaped_tab_boundaries() {
        let cluster = "e\u{0301}";
        let marker = ">>\\u{0009}<<";
        for (expected_size, padding) in [(511, 484), (512, 485)] {
            let line = format!("{}{}\t", "a".repeat(padding), cluster);
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[escaped] \"{}{}{}\"", "a".repeat(padding), cluster, marker);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}{}\t", "a".repeat(486), cluster);
        let full = format!("[escaped] \"{}{}{}\"", "a".repeat(486), cluster, marker);
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_bidi_escape_with_multibyte_boundaries() {
        let controls = [
            ('\u{061c}', "061C"),
            ('\u{200e}', "200E"),
            ('\u{200f}', "200F"),
            ('\u{202a}', "202A"),
            ('\u{202b}', "202B"),
            ('\u{202c}', "202C"),
            ('\u{202d}', "202D"),
            ('\u{202e}', "202E"),
            ('\u{2066}', "2066"),
            ('\u{2067}', "2067"),
            ('\u{2068}', "2068"),
            ('\u{2069}', "2069"),
        ];
        for (control, code) in controls {
            let escaped = format!("\\u{{{code}}}");
            for (expected_size, padding) in [(511, 483), (512, 484)] {
                let line = format!("{}漢{control}x", "a".repeat(padding));
                let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
                let expected = format!("[escaped] \"{}漢{}>>x<<\"", "a".repeat(padding), escaped);
                assert_eq!(marked, expected, "U+{code}");
                assert_eq!(marked.len(), expected_size, "U+{code}");
                assert!(!marked.contains(control), "U+{code}");
                assert!(!marked.contains("[truncated:"), "U+{code}");
            }

            let over_limit = format!("{}漢{control}x", "a".repeat(485));
            let full = format!("[escaped] \"{}漢{}>>x<<\"", "a".repeat(485), escaped);
            assert_eq!(full.len(), 513, "U+{code}");
            assert!(
                bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none(),
                "U+{code}"
            );
        }
    }

    #[test]
    fn safe_marked_line_bidi_target_with_multibyte_boundaries() {
        let controls = [
            ('\u{061c}', "061C"),
            ('\u{200e}', "200E"),
            ('\u{200f}', "200F"),
            ('\u{202a}', "202A"),
            ('\u{202b}', "202B"),
            ('\u{202c}', "202C"),
            ('\u{202d}', "202D"),
            ('\u{202e}', "202E"),
            ('\u{2066}', "2066"),
            ('\u{2067}', "2067"),
            ('\u{2068}', "2068"),
            ('\u{2069}', "2069"),
        ];
        for (control, code) in controls {
            let marker = format!(">>\\u{{{code}}}<<");
            for (expected_size, padding) in [(511, 484), (512, 485)] {
                let line = format!("{}漢{control}", "a".repeat(padding));
                let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
                let expected = format!("[escaped] \"{}漢{}\"", "a".repeat(padding), marker);
                assert_eq!(marked, expected, "U+{code}");
                assert_eq!(marked.len(), expected_size, "U+{code}");
                assert!(!marked.contains(control), "U+{code}");
                assert!(!marked.contains("[truncated:"), "U+{code}");
            }

            let over_limit = format!("{}漢{control}", "a".repeat(486));
            let full = format!("[escaped] \"{}漢{}\"", "a".repeat(486), marker);
            assert_eq!(full.len(), 513, "U+{code}");
            assert!(
                bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none(),
                "U+{code}"
            );
        }
    }

    #[test]
    fn safe_marked_line_line_separator_targets_with_multibyte_boundaries() {
        for (character, escaped) in [('\u{2028}', "\\u{2028}"), ('\u{2029}', "\\u{2029}")] {
            let marker = format!(">>{escaped}<<");
            for (expected_size, padding) in [(511, 484), (512, 485)] {
                let line = format!("{}漢{character}", "a".repeat(padding));
                let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
                let expected = format!("[escaped] \"{}漢{}\"", "a".repeat(padding), marker);
                assert_eq!(marked, expected);
                assert_eq!(marked.len(), expected_size);
                assert!(!marked.contains(character));
                assert!(!marked.contains("[truncated:"));
            }

            let over_limit = format!("{}漢{character}", "a".repeat(486));
            let full = format!("[escaped] \"{}漢{}\"", "a".repeat(486), marker);
            assert_eq!(full.len(), 513);
            assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
        }
    }

    #[test]
    fn safe_marked_line_eof_multibyte_context_boundaries() {
        for (expected_size, padding) in [(511, 496), (512, 497)] {
            let line = format!("{}漢", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
            let expected = format!("[raw] \"{}漢>><<\"", "a".repeat(padding));
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}漢", "a".repeat(498));
        let full = format!("[raw] \"{}漢>><<\"", "a".repeat(498));
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count() + 1).is_none());
    }

    #[test]
    fn safe_marked_line_eof_after_combining_sequence_boundaries() {
        let cluster = format!("e{}", "\u{0301}".repeat(30));
        assert_eq!(cluster.len(), 61);
        for (expected_size, padding) in [(511, 438), (512, 439)] {
            let line = format!("{}{}", "a".repeat(padding), cluster);
            let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
            let expected = format!("[raw] \"{}{}>><<\"", "a".repeat(padding), cluster);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(marked.ends_with(&format!("{cluster}>><<\"")));
        }

        let over_limit = format!("{}{}", "a".repeat(440), cluster);
        let full = format!("[raw] \"{}{}>><<\"", "a".repeat(440), cluster);
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count() + 1).is_none());
    }

    #[test]
    fn safe_marked_line_combining_cluster_adjacent_to_marker_boundaries() {
        let cluster = format!("e{}", "\u{0301}".repeat(30));
        assert_eq!(cluster.len(), 61);
        for (expected_size, padding) in [(511, 437), (512, 438)] {
            let left_line = format!("{}{}x", "a".repeat(padding), cluster);
            let left_marked =
                bounded_safe_marked_line(&left_line, left_line.chars().count()).unwrap();
            let left_expected = format!("[raw] \"{}{}>>x<<\"", "a".repeat(padding), cluster);
            assert_eq!(left_marked, left_expected);
            assert_eq!(left_marked.len(), expected_size);
            assert!(!left_marked.contains("[truncated:"));

            let right_line = format!("x{}{}", cluster, "b".repeat(padding));
            let right_marked = bounded_safe_marked_line(&right_line, 1).unwrap();
            let right_expected = format!("[raw] \">>x<<{}{}\"", cluster, "b".repeat(padding));
            assert_eq!(right_marked, right_expected);
            assert_eq!(right_marked.len(), expected_size);
            assert!(!right_marked.contains("[truncated:"));
        }

        let over_limit_left = format!("{}{}x", "a".repeat(439), cluster);
        let over_limit_right = format!("x{}{}", cluster, "b".repeat(439));
        let full_left = format!("[raw] \"{}{}>>x<<\"", "a".repeat(439), cluster);
        let full_right = format!("[raw] \">>x<<{}{}\"", cluster, "b".repeat(439));
        assert_eq!(full_left.len(), 513);
        assert_eq!(full_right.len(), 513);
        assert!(
            bounded_safe_marked_line(&over_limit_left, over_limit_left.chars().count()).is_none()
        );
        assert!(bounded_safe_marked_line(&over_limit_right, 1).is_none());
    }

    #[test]
    fn safe_marked_line_label_tracks_only_the_visible_excerpt() {
        let omitted_left_tab = format!("\t{}x{}", "a".repeat(300), "b".repeat(300));
        let raw_excerpt = bounded_safe_marked_line(&omitted_left_tab, 303).unwrap();
        let expected_raw = format!(
            "[raw] \"{}x>>b<<{} [truncated: left]\"",
            "a".repeat(181),
            "b".repeat(299)
        );
        assert_eq!(raw_excerpt, expected_raw);
        assert_eq!(raw_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);

        let visible_tab = format!("{}\t{}", "a".repeat(300), "b".repeat(300));
        let escaped_excerpt = bounded_safe_marked_line(&visible_tab, 303).unwrap();
        let expected_escaped = format!(
            "[escaped] \"{}\\u{{0009}}b>>b<<{} [truncated: left]\"",
            "a".repeat(170),
            "b".repeat(298)
        );
        assert_eq!(escaped_excerpt, expected_escaped);
        assert_eq!(escaped_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);

        let omitted_right_tab = format!("{}x{}\t", "a".repeat(300), "b".repeat(300));
        let raw_excerpt = bounded_safe_marked_line(&omitted_right_tab, 303).unwrap();
        let expected_raw = format!(
            "[raw] \"{}xb>>b<<{} [truncated: right]\"",
            "a".repeat(300),
            "b".repeat(178)
        );
        assert_eq!(raw_excerpt, expected_raw);
        assert_eq!(raw_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_two_sided_truncation_label_and_marker() {
        let omitted_tab = format!("\t{}x{}", "a".repeat(600), "b".repeat(600));
        let raw_excerpt = bounded_safe_marked_line(&omitted_tab, 602).unwrap();
        let expected_raw = format!(
            "[raw] \"{}>>x<<{} [truncated: left,right]\"",
            "a".repeat(238),
            "b".repeat(237)
        );
        assert_eq!(raw_excerpt, expected_raw);
        assert_eq!(raw_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);

        let marked_tab = format!("{}\t{}", "a".repeat(600), "b".repeat(600));
        let escaped_excerpt = bounded_safe_marked_line(&marked_tab, 601).unwrap();
        let expected_escaped = format!(
            "[escaped] \"{}>>\\u{{0009}}<<{} [truncated: left,right]\"",
            "a".repeat(232),
            "b".repeat(232)
        );
        assert_eq!(escaped_excerpt, expected_escaped);
        assert_eq!(escaped_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_maximizes_context_before_balancing() {
        let line = format!("{}X{}", "a".repeat(300), "b".repeat(300));
        let marked = bounded_safe_marked_line(&line, 301).unwrap();
        let expected = format!(
            "[raw] \"{}>>X<<{} [truncated: left]\"",
            "a".repeat(181),
            "b".repeat(300)
        );
        let balanced = format!(
            "[raw] \"{}>>X<<{} [truncated: left,right]\"",
            "a".repeat(237),
            "b".repeat(237)
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert_eq!(balanced.len(), 511);
        assert!(181 + 300 > 237 + 237);
    }

    #[test]
    fn safe_marked_line_matches_exhaustive_reference_candidates() {
        fn reference(line: &str, column: usize) -> Option<String> {
            let chars: Vec<char> = line.chars().collect();
            let index = if column == 0 {
                chars.len()
            } else {
                (column - 1).min(chars.len())
            };
            let at_end = index == chars.len();
            let left = &chars[..index];
            let target = if at_end { None } else { Some(chars[index]) };
            let right_start = index + usize::from(!at_end);
            let right = &chars[right_start..];
            let escape = |ch: char| match ch {
                '\t' => "\\u{0009}".to_string(),
                '\u{0001}' => "\\u{0001}".to_string(),
                '"' => "\\\"".to_string(),
                '\\' => "\\\\".to_string(),
                _ => ch.to_string(),
            };
            let mut candidates = Vec::new();
            for omitted_left in 0..=left.len() {
                for omitted_right in 0..=right.len() {
                    let left_chars = &left[omitted_left..];
                    let right_chars = &right[..right.len() - omitted_right];
                    let truncated_left = omitted_left > 0;
                    let truncated_right = omitted_right > 0;
                    let suffix = match (truncated_left, truncated_right) {
                        (true, true) => " [truncated: left,right]",
                        (true, false) => " [truncated: left]",
                        (false, true) => " [truncated: right]",
                        (false, false) => "",
                    };
                    let visible_escape = |ch| matches!(ch, '\t' | '\u{0001}');
                    let has_visible_escape = left_chars.iter().any(|&ch| visible_escape(ch))
                        || target.is_some_and(visible_escape)
                        || right_chars.iter().any(|&ch| visible_escape(ch));
                    let label = if has_visible_escape {
                        "[escaped]"
                    } else {
                        "[raw]"
                    };
                    let left_text: String = left_chars.iter().map(|&ch| escape(ch)).collect();
                    let target_text = target.map(escape).unwrap_or_default();
                    let right_text: String = right_chars.iter().map(|&ch| escape(ch)).collect();
                    let rendered =
                        format!("{label} \"{left_text}>>{target_text}<<{right_text}{suffix}\"");
                    if rendered.len() <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES {
                        let left_bytes: usize = left_chars.iter().map(|&ch| escape(ch).len()).sum();
                        let right_bytes: usize =
                            right_chars.iter().map(|&ch| escape(ch).len()).sum();
                        candidates.push((
                            (
                                -((left_bytes + right_bytes) as isize),
                                left_bytes.abs_diff(right_bytes),
                                -(left_bytes as isize),
                            ),
                            rendered,
                        ));
                    }
                }
            }
            candidates
                .into_iter()
                .min_by_key(|candidate| candidate.0)
                .map(|candidate| candidate.1)
        }

        let cases = [
            (
                format!("\t{}\"\\x{}", "a".repeat(268), "b".repeat(270)),
                272,
            ),
            (format!("{}\t{}", "a".repeat(270), "b".repeat(270)), 271),
            (
                format!("{}e\u{0301}\u{0001}{}", "a".repeat(12), "b".repeat(12)),
                13,
            ),
        ];
        for (line, column) in cases {
            assert_eq!(
                bounded_safe_marked_line(&line, column),
                reference(&line, column),
                "column={column}"
            );
        }
    }

    #[test]
    fn safe_marked_line_handles_very_long_ascii_context() {
        let line = format!("{}X{}", "a".repeat(100_000), "b".repeat(100_000));
        let marked = bounded_safe_marked_line(&line, 100_001).unwrap();
        let expected = format!(
            "[raw] \"{}>>X<<{} [truncated: left,right]\"",
            "a".repeat(238),
            "b".repeat(237)
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_display_escapes_controls_bidi_and_quotes_without_ambiguity() {
        assert_eq!(
            safe_display("literal \\u{001B}"),
            "[raw] \"literal \\\\u{001B}\""
        );
        assert_eq!(safe_display("\u{1b}"), "[escaped] \"\\u{001B}\"");
        assert_eq!(
            safe_display("\"\\\t\u{202e}\u{200b}\u{feff}"),
            "[escaped] \"\\\"\\\\\\u{0009}\\u{202E}\\u{200B}\\u{FEFF}\""
        );
        assert_eq!(
            safe_display("\u{061c}\u{200e}\u{200f}\u{2028}\u{2029}\u{2066}\u{2069}"),
            "[escaped] \"\\u{061C}\\u{200E}\\u{200F}\\u{2028}\\u{2029}\\u{2066}\\u{2069}\""
        );
        let controls: String = (0..=0x1f)
            .chain(std::iter::once(0x7f))
            .chain(0x80..=0x9f)
            .filter_map(char::from_u32)
            .collect();
        let expected: String = controls
            .chars()
            .map(|ch| format!("\\u{{{:04X}}}", ch as u32))
            .collect();
        assert_eq!(safe_display(&controls), format!("[escaped] \"{expected}\""));
    }

    #[cfg(unix)]
    #[test]
    fn safe_display_path_escapes_invalid_utf8_bytes() {
        let path = Path::new(std::ffi::OsStr::from_bytes(b"caf\xc3\xa9-\xff\xe2\x82"));
        assert_eq!(
            safe_display_path(path),
            "[escaped] \"café-\\xFF\\xE2\\x82\""
        );
    }

    #[test]
    fn safe_display_covers_exact_bidi_control_set() {
        let bidi_controls = [
            0x061c, 0x200e, 0x200f, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e, 0x2066, 0x2067, 0x2068,
            0x2069,
        ];
        let text: String = bidi_controls
            .iter()
            .filter_map(|&codepoint| char::from_u32(codepoint))
            .collect();
        let expected: String = bidi_controls
            .iter()
            .map(|codepoint| format!("\\u{{{codepoint:04X}}}"))
            .collect();
        assert_eq!(safe_display(&text), format!("[escaped] \"{expected}\""));
        assert_eq!(
            safe_display("\u{200c}\u{200d}\u{2065}\u{206a}"),
            "[raw] \"\u{200c}\u{200d}\u{2065}\u{206a}\""
        );
    }

    #[test]
    fn diagnostic_escapes_external_filename_and_hint_controls() {
        let rendered = super::render_diagnostic(
            Path::new("source\u{202e}\u{feff}.dso"),
            1,
            1,
            Some("// \u{200b}"),
            "error",
            "bad",
            "hint\u{2028}\u{2029}\u{feff}",
        );
        assert!(
            rendered
                .contains("[escaped] \"source\\u{202E}\\u{FEFF}.dso\":1:1: error: [raw] \"bad\"")
        );
        assert!(rendered.contains("[escaped] \">>/<</ \\u{200B}\""));
        assert!(rendered.contains("hint: [escaped] \"hint\\u{2028}\\u{2029}\\u{FEFF}\""));
    }

    fn compile(source: &str) -> Result<Vec<Instruction>, String> {
        let program = super::compile(source)?;
        let mut nodes: Vec<_> = program.nodes.into_iter().map(Some).collect();
        let mut current = program.start;
        let mut instructions = Vec::new();
        loop {
            let node = nodes[current].take().ok_or("repeated node")?;
            match node.kind {
                map::BoxKind::Start => {}
                map::BoxKind::End => break,
                map::BoxKind::Instruction(instruction) => instructions.push(instruction),
                _ => return Err("not a linear path".into()),
            }
            current = node.exits[0].ok_or("missing path")?;
        }
        Ok(instructions)
    }

    fn text_outputs(source: &str) -> Vec<String> {
        compile(source)
            .unwrap()
            .into_iter()
            .map(|instruction| match instruction {
                Instruction::ChirpText(text) => text,
                other => panic!("unexpected instruction: {other:?}"),
            })
            .collect()
    }

    #[test]
    fn for_loop_scopes_control_variable_and_consumes_caffeine_per_body_entry() {
        let make_node = |kind, exits| map::BoxNode {
            row: 0,
            left: 0,
            right: 0,
            grid_left: 0,
            grid_right: 0,
            kind,
            exits,
        };
        let variable_value = || Expression::Value(Value::Variable("i".into()));
        let mut program = map::Program {
            nodes: vec![
                make_node(map::BoxKind::Start, [Some(1), None]),
                make_node(
                    map::BoxKind::Instruction(Instruction::Assign(
                        "i".into(),
                        Expression::Value(Value::Integer("99".into())),
                        true,
                        false,
                    )),
                    [Some(2), None],
                ),
                make_node(
                    map::BoxKind::For {
                        variable: "i".into(),
                        initial: map::ForValue::Expression(Expression::Value(Value::Integer(
                            "1".into(),
                        ))),
                        condition: super::parse_condition("i <= 3", false).unwrap(),
                        update: map::ForValue::Expression(Expression::Add(vec![
                            variable_value(),
                            Expression::Value(Value::Integer("1".into())),
                        ])),
                    },
                    [Some(3), Some(4)],
                ),
                make_node(
                    map::BoxKind::Instruction(Instruction::ChirpValue(variable_value())),
                    [Some(2), None],
                ),
                make_node(
                    map::BoxKind::Instruction(Instruction::ChirpValue(variable_value())),
                    [Some(5), None],
                ),
                make_node(map::BoxKind::End, [None, None]),
            ],
            start: 0,
            caffeine: 3,
            source_lines: vec![String::new(), String::new()],
            functions: std::collections::HashMap::new(),
            function_order: Vec::new(),
            local_names: std::collections::HashSet::new(),
            automatic_local_names: std::collections::HashSet::new(),
            shared_names: std::collections::HashSet::from(["i".to_owned()]),
        };
        let mut output = Vec::new();
        let caffeine =
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), true)
                .unwrap();
        assert_eq!(output, b"1\n2\n3\n99\n");
        assert_eq!(caffeine, 0);

        program.caffeine = 0;
        output.clear();
        let error =
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), true)
                .unwrap_err();
        assert!(error.1.contains("caffeine exhausted before for body"));
        assert!(output.is_empty());
    }

    #[test]
    fn each_loop_handles_empty_and_nonempty_lists_at_caffeine_boundaries() {
        let empty = each_source(0, "", "[]", "[chirp(item)]", "[chirp(\"done\")]→[end]");
        let program = super::compile_with_options(&empty, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), true),
            Ok(0)
        );
        assert_eq!(output, b"done\n");

        let available = each_source(1, "", "[1, 2]", "[chirp(item)]", "[chirp(\"done\")]→[end]");
        let program = super::compile_with_options(&available, &mut Vec::new(), None, true).unwrap();
        output.clear();
        let error =
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), true)
                .unwrap_err();
        assert!(error.1.contains("caffeine exhausted before each body"));
        assert_eq!(output, b"1\n");

        let invalid_type = each_source(0, "", "\"not iterable\"", "[chirp(item)]", "[end]");
        let program =
            super::compile_with_options(&invalid_type, &mut Vec::new(), None, true).unwrap();
        output.clear();
        let error =
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), true)
                .unwrap_err();
        assert!(error.1.contains("each target must be a list"));
        assert!(!error.1.contains("caffeine exhausted"));
    }

    #[test]
    fn each_loop_snapshots_outer_order_but_keeps_nested_elements_by_reference() {
        let source = each_source(
            3,
            "[web items = [[1], [2]]]→",
            "items",
            "[chirp(item)]→[push(items, [3])]→[push(item, 9)]",
            "[chirp(items)]→[end]",
        );
        let program = super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        let caffeine =
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), true)
                .unwrap();
        assert_eq!(output, b"[1]\n[2]\n[[1, 9], [2, 9], [3], [3]]\n");
        assert_eq!(caffeine, 1);
    }

    #[test]
    fn each_loop_shadows_and_restores_shared_values_and_enforces_scope() {
        let source = each_source(
            2,
            "[web item = 99]→",
            "[1, 2]",
            "[chirp(item)]",
            "[chirp(item)]→[end]",
        );
        let program = super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), true),
            Ok(0)
        );
        assert_eq!(output, b"1\n2\n99\n");

        let readonly = each_source(1, "", "[1]", "[item = 9]", "[end]");
        let error = super::compile_with_options(&readonly, &mut Vec::new(), None, true)
            .err()
            .unwrap();
        assert!(format!("{error:?}").contains("control variable cannot be assigned"));

        let undeclared_after = each_source(1, "", "[1]", "[chirp(item)]", "[chirp(item)]→[end]");
        let error = super::compile_with_options(&undeclared_after, &mut Vec::new(), None, true)
            .err()
            .unwrap();
        assert!(format!("{error:?}").contains("for control variable is out of scope: item"));

        let local_conflict = each_source(1, "[local item = 9]→", "[1]", "[chirp(item)]", "[end]");
        let error = super::compile_with_options(&local_conflict, &mut Vec::new(), None, true)
            .err()
            .unwrap();
        assert!(format!("{error:?}").contains("for control variable conflicts"));
    }

    #[test]
    fn nested_each_loops_keep_independent_iteration_state() {
        let box_node = |kind, exits| map::BoxNode {
            row: 0,
            left: 0,
            right: 0,
            grid_left: 0,
            grid_right: 0,
            kind,
            exits,
        };
        let each = |variable: &str, values: &[&str]| map::BoxKind::Each {
            variable: variable.into(),
            expression: Expression::List(
                values
                    .iter()
                    .map(|value| Expression::Value(Value::Integer((*value).into())))
                    .collect(),
            ),
        };
        let chirp = |variable: &str| {
            map::BoxKind::Instruction(Instruction::ChirpValue(Expression::Value(Value::Variable(
                variable.into(),
            ))))
        };
        let program = map::Program {
            nodes: vec![
                box_node(map::BoxKind::Start, [Some(1), None]),
                box_node(each("outer", &["1", "2"]), [Some(2), Some(5)]),
                box_node(each("inner", &["3", "4"]), [Some(3), Some(1)]),
                box_node(chirp("outer"), [Some(4), None]),
                box_node(chirp("inner"), [Some(2), None]),
                box_node(
                    map::BoxKind::Instruction(Instruction::ChirpText("done".into())),
                    [Some(6), None],
                ),
                box_node(map::BoxKind::End, [None, None]),
            ],
            start: 0,
            caffeine: 6,
            source_lines: vec![String::new(), String::new()],
            functions: std::collections::HashMap::new(),
            function_order: Vec::new(),
            local_names: std::collections::HashSet::new(),
            automatic_local_names: std::collections::HashSet::new(),
            shared_names: std::collections::HashSet::new(),
        };
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), true),
            Ok(0)
        );
        assert_eq!(output, b"1\n3\n1\n4\n2\n3\n2\n4\ndone\n");
    }

    #[test]
    fn for_loop_rejects_a_same_name_local_declaration() {
        let for_box = "[for (i = 1; i <= 1; i = i + 1)]";
        let first = format!("[start]→[local i = 9]→{for_box}─[true]→[end]");
        let column = first.find(for_box).unwrap();
        let source = format!(
            "[☕ = 0]\n{first}\n{:column$}│\n{:column$}[false]\n{:column$}↓\n{:column$}[end]",
            "", "", "", "",
        );
        let error = super::compile_with_options(&source, &mut Vec::new(), None, true)
            .err()
            .unwrap();
        assert!(
            format!("{error:?}").contains("for control variable conflicts"),
            "{error:?}"
        );
    }

    #[test]
    fn for_loop_rejects_out_of_scope_reads_unless_a_shared_name_exists() {
        let make_source = |shared: bool| {
            let for_box = if shared {
                "[for (i = 1; i < 1; i = i + 1)]"
            } else {
                "[for (i = 1; i <= 1; i = i + 1)]"
            };
            let prefix = if shared {
                format!("[start]→[web i = 99]→{for_box}")
            } else {
                format!("[start]→{for_box}")
            };
            let first = format!("{prefix}─[true]→[end]");
            let column = first.find(for_box).unwrap();
            format!(
                "[☕ = 0]\n{first}\n{:column$}│\n{:column$}[false]\n{:column$}↓\n{:column$}[chirp(i)]→[end]",
                "", "", "", "",
            )
        };

        let no_shared = make_source(false);
        let error = super::compile_with_options(&no_shared, &mut Vec::new(), None, true)
            .err()
            .unwrap();
        assert!(
            format!("{error:?}").contains("for control variable is out of scope: i"),
            "{error:?}"
        );

        let shared = make_source(true);
        let program = super::compile_with_options(&shared, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"99\n");
    }

    #[test]
    fn for_loop_control_names_cannot_collide_with_function_parameters_or_automatic_locals() {
        let for_node = || map::BoxNode {
            row: 0,
            left: 0,
            right: 0,
            grid_left: 0,
            grid_right: 0,
            kind: map::BoxKind::For {
                variable: "index".into(),
                initial: map::ForValue::Expression(Expression::Value(Value::Integer("0".into()))),
                condition: super::parse_condition("true", false).unwrap(),
                update: map::ForValue::Expression(Expression::Value(Value::Integer("1".into()))),
            },
            exits: [None, None],
        };
        let make_program = |nodes| map::Program {
            nodes,
            start: 0,
            caffeine: 0,
            source_lines: Vec::new(),
            functions: std::collections::HashMap::new(),
            function_order: Vec::new(),
            local_names: std::collections::HashSet::new(),
            automatic_local_names: std::collections::HashSet::new(),
            shared_names: std::collections::HashSet::new(),
        };
        let parameter = super::FunctionParameter {
            name: "index".into(),
            default: None,
            default_position: None,
        };
        let parameter_error =
            super::validate_loop_variable_names(&make_program(vec![for_node()]), &[parameter])
                .unwrap_err();
        assert!(
            format!("{parameter_error:?}").contains("conflicts with a parameter or local name")
        );

        let automatic_local = map::BoxNode {
            row: 1,
            left: 0,
            right: 0,
            grid_left: 0,
            grid_right: 0,
            kind: map::BoxKind::Instruction(Instruction::Assign(
                "index".into(),
                Expression::Value(Value::Integer("1".into())),
                false,
                false,
            )),
            exits: [None, None],
        };
        let local_error = super::validate_implicit_function_local_loop_names(
            &make_program(vec![for_node(), automatic_local]),
            &std::collections::HashSet::new(),
        )
        .unwrap_err();
        assert!(format!("{local_error:?}").contains("conflicts with a parameter or local name"));
        assert!(
            super::validate_implicit_function_local_loop_names(
                &make_program(vec![for_node()]),
                &std::collections::HashSet::from(["index".to_owned()]),
            )
            .is_ok()
        );
    }

    #[test]
    fn compiles_existing_fixture() {
        let source = include_str!("../../compat-tests/materials/hello.dso");
        assert_eq!(text_outputs(source), ["Hello, World!"]);
        let vertical = include_str!("../../compat-tests/materials/hello_vertical.dso");
        assert_eq!(text_outputs(vertical), ["Hello, World!"]);
    }

    #[test]
    fn experimental_numeric_functions_run_with_nested_calls() {
        let call_without_flag = "[☕ = 0]\n[start]→[answer = add(20, 22)]→[chirp(answer)]→[end]";
        assert!(super::compile_with_warnings(call_without_flag, &mut Vec::new()).is_err());
        let invalid_direct_call = "[☕ = 0]\n\
function add(left, right) returns\n\
[function start]→[return left + right]\n\
[start]→[chirp(add(20))]→[end]";
        assert!(
            super::compile_with_options(&invalid_direct_call, &mut Vec::new(), None, true).is_err()
        );

        let source = "[☕ = 0]\n\
function twice(value) returns\n\
[function start]→[chirp(add(value, value))]→[result = add(value, value)]→[return result]\n\
function add(left, right) returns\n\
[function start]→[return left + right]\n\
[start]→[answer = twice(21)]→[chirp(answer)]→[chirp(add(20, 22))]→[end]";
        assert!(super::compile_with_warnings(source, &mut Vec::new()).is_err());

        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false,),
            Ok(0)
        );
        assert_eq!(output, b"42\n42\n42\n");
    }

    #[test]
    fn experimental_boolean_function_arguments_returns_and_defaults() {
        let source = include_str!("../examples/boolean_function_values.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"false\ntrue\nfalse\n");
        assert!(super::compile_with_warnings(source, &mut Vec::new()).is_err());

        let invalid_numeric_use = "[☕ = 0]\n\
function add_one(value) returns\n\
[function start]→[return value + 1]\n\
[start]→[answer = add_one(true)]→[chirp(answer)]→[end]";
        let program =
            super::compile_with_options(invalid_numeric_use, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(
            error
                .1
                .contains("numeric expression requires integer values")
        );
    }

    #[test]
    fn experimental_boolean_function_calls_work_in_conditions_and_returns() {
        let source = "[☕ = 0]\n\
function flag(value) returns\n\
[function start]→[return value]\n\
function relay(value) returns\n\
[function start]→[answer = (flag(value)) && (true)]→[return answer]\n\
function marker() returns\n\
[function start]→[chirp(\"unexpected\")]→[return true]\n\
[start]→[answer = (flag(true)) && (!flag(false))]→[chirp(answer)]→\
[chirp((flag(false)) && (marker()))]→\
[chirp((flag(true)) || (marker()))]→\
[answer = relay(false)]→[chirp(answer)]→[end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"true\nfalse\ntrue\nfalse\n");

        let invalid_call = "[☕ = 0]\n\
function flag() returns\n\
[function start]→[return true]\n\
[start]→[chirp((flag()) && (missing()))]→[end]";
        let Err(error) = super::compile_with_options(invalid_call, &mut Vec::new(), None, true)
        else {
            panic!("undefined function in condition should fail compilation");
        };
        assert!(format!("{error:?}").contains("undefined function: missing"));

        let invalid_arguments = "[☕ = 0]\n\
function flag(value) returns\n\
[function start]→[return value]\n\
[start]→[chirp((flag()) && (true))]→[end]";
        let Err(error) =
            super::compile_with_options(invalid_arguments, &mut Vec::new(), None, true)
        else {
            panic!("invalid function arguments in a condition should fail compilation");
        };
        assert!(format!("{error:?}").contains("function flag expects 1 arguments; got 0"));

        let numeric_result = "[☕ = 0]\n\
function numeric() returns\n\
[function start]→[return 1]\n\
[start]→[chirp((numeric()) && (true))]→[end]";
        let program =
            super::compile_with_options(numeric_result, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(
            error
                .1
                .contains("condition requires a boolean value: numeric()")
        );
    }

    #[test]
    fn experimental_boolean_function_calls_can_drive_while_conditions() {
        let prefix = "[☕ = 1]\n\
function should_continue(value) returns\n\
[function start]→[return value]\n";
        for (running, expected, remaining) in [
            (true, b"tick\n".as_slice(), 0),
            (false, b"stop\n".as_slice(), 1),
        ] {
            let main_prefix = "[start]→";
            let condition = format!("[while(should_continue({running}))]");
            let mut source =
                format!("{prefix}{main_prefix}{condition}─[true]→[chirp(\"tick\")]→[end]\n");
            let column = main_prefix.chars().count();
            source.push_str(&format!(
                "{}│\n{}[false]\n{}↓\n{}[chirp(\"stop\")]→[end]",
                " ".repeat(column),
                " ".repeat(column),
                " ".repeat(column),
                " ".repeat(column),
            ));

            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let mut output = Vec::new();
            assert_eq!(
                super::execute_with_camera(
                    &program,
                    &mut output,
                    None,
                    Path::new("<source>"),
                    false,
                ),
                Ok(remaining)
            );
            assert_eq!(output, expected);
        }
    }

    #[test]
    fn experimental_function_comparisons_work_across_condition_surfaces() {
        let source = "[☕ = 0]\n\
function score() returns\n\
[function start]→[return 4]\n\
function higher_score() returns\n\
[function start]→[return 5]\n\
function bump() returns\n\
[function start]→[web count = web count + 1]→[return web count]\n\
function is_above_threshold() returns\n\
[function start]→[return score() > 3]\n\
function is_lower() returns\n\
[function start]→[return score() < higher_score()]\n\
function length_matches() returns\n\
[function start]→[return length(\"four\") == score()]\n\
[start]→[web count = 0]→[chirp((score()) > 3)]→\
[chirp(3 < (score()))]→\
[chirp((score() > 3))]→\
[chirp(score() < higher_score())]→\
[matched = score() == 5]→[chirp(matched)]→\
[paired = score() < higher_score()]→[chirp(paired)]→\
[ordered = bump() < bump()]→[chirp(ordered)]→[chirp(web count)]→\
[chirp(!((score() < 3)))]→\
[chirp(is_above_threshold())]→[chirp(is_lower())]→\
[chirp(length_matches())]→[end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"true\ntrue\ntrue\ntrue\nfalse\ntrue\ntrue\n2\ntrue\ntrue\ntrue\ntrue\n"
        );

        let condition_prefix = "[☕ = 0]\n\
function score() returns\n\
[function start]→[return 4]\n\
[start]→";
        let column = "[start]→".chars().count();
        for (condition, expected) in [
            ("[if(score() < 5 < 10)]", "yes\n"),
            ("[if(!(score() < 5 < 10))]", "no\n"),
        ] {
            let condition_source = format!(
                "{condition_prefix}{condition}─[true]→[chirp(\"yes\")]→[end]\n\
{}│\n{}[false]\n{}↓\n{}[chirp(\"no\")]→[end]",
                " ".repeat(column),
                " ".repeat(column),
                " ".repeat(column),
                " ".repeat(column),
            );
            let condition_program =
                super::compile_with_options(&condition_source, &mut Vec::new(), None, true)
                    .unwrap();
            let mut condition_output = Vec::new();
            assert_eq!(
                super::execute_with_camera(
                    &condition_program,
                    &mut condition_output,
                    None,
                    Path::new("<source>"),
                    false,
                ),
                Ok(0)
            );
            assert_eq!(condition_output, expected.as_bytes());
        }

        for expression in ["score(1) > 3"] {
            let invalid = format!(
                "[☕ = 0]\n\
function score() returns\n\
[function start]→[return 4]\n\
[start]→[chirp({expression})]→[end]"
            );
            assert!(
                super::compile_with_options(&invalid, &mut Vec::new(), None, true).is_err(),
                "comparison should be rejected: {expression}"
            );
        }
    }

    #[test]
    fn experimental_function_comparison_chains_preserve_order_and_short_circuit() {
        let source =
            include_str!("../../drunkspider-prototype/examples/function_comparison_chains.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"true\ntrue\nfalse\ntrue\n2\ntrue\nfalse\nfalse\n2\n"
        );
    }

    #[test]
    fn experimental_function_calls_work_in_value_expressions() {
        let source =
            include_str!("../../drunkspider-prototype/examples/function_value_expressions.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"3\n34\n5!\n1\n8\n11!\n19\n13\n14\n13\n");

        let undefined_call = "[☕ = 0]\n[start]→[answer = absent() + 1]→[end]";
        assert!(super::compile_with_options(undefined_call, &mut Vec::new(), None, true).is_err());
        let void_call = "[☕ = 0]\n\
function empty()\n\
[function start]→[return]\n\
[start]→[answer = empty() + 1]→[end]";
        assert!(super::compile_with_options(void_call, &mut Vec::new(), None, true).is_err());
        let invalid_arity = "[☕ = 0]\n\
function identity(value) returns\n\
[function start]→[return value]\n\
[start]→[answer = identity() + 1]→[end]";
        assert!(super::compile_with_options(invalid_arity, &mut Vec::new(), None, true).is_err());
        let undefined_builtin_argument = "[☕ = 0]\n\
[start]→[length(absent())]→[end]";
        assert!(
            super::compile_with_options(undefined_builtin_argument, &mut Vec::new(), None, true)
                .is_err()
        );
    }

    #[test]
    fn for_loop_function_calls_run_once_per_initialization_and_update() {
        let source = "[☕ = 3]\n\
function first() returns\n\
[function start]→[chirp(\"init\")]→[return 0]\n\
function next(value) returns\n\
[function start]→[chirp(\"update\")]→[return value]\n\
[start]→[for (i = first() + 1; i <= 3; i = next(i) + 1)]─[true]→[chirp(i)]→[continue]\n         │\n         [false]\n         ↓\n         [end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"init\n1\nupdate\n2\nupdate\n3\nupdate\n");

        let false_condition = "[☕ = 0]\n\
function first() returns\n\
[function start]→[chirp(\"init\")]→[return 4]\n\
function next(value) returns\n\
[function start]→[chirp(\"update\")]→[return value + 1]\n\
[start]→[for (i = first(); i <= 3; i = next(i))]─[true]→[chirp(i)]→[continue]\n         │\n         [false]\n         ↓\n         [end]";
        let program =
            super::compile_with_options(false_condition, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"init\n");

        let non_integer = "[☕ = 0]\n\
function first() returns\n\
[function start]→[return \"1\"]\n\
[start]→[for (i = first(); i <= 3; i = i + 1)]─[true]→[chirp(i)]→[continue]\n         │\n         [false]\n         ↓\n         [end]";
        let program =
            super::compile_with_options(non_integer, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("for control variable must be an integer"));

        assert!(
            super::compile_with_options(source, &mut Vec::new(), None, false).is_err(),
            "for-header function calls must remain experimental"
        );
        for invalid in [
            "[☕ = 0]\n\
function empty()\n\
[function start]→[return]\n\
[start]→[for (i = empty(); i < 3; i = i + 1)]─[true]→[continue]",
            "[☕ = 0]\n\
function first() returns\n\
[function start]→[return 1]\n\
[start]→[for (i = first(); i < 3; i = i + first())]─[true]→[i = 2]→[continue]",
            "[☕ = 0]\n\
function first() returns\n\
[function start]→[return 1]\n\
[start]→[for (i = first() == 1 && true; i < 3; i = i + 1)]─[true]→[continue]",
            "[☕ = 0]\n\
function first() returns\n\
[function start]→[return 1]\n\
[start]→[for (i = 1; i < 3; i = first() == 1 && true)]─[true]→[continue]",
            "[☕ = 0]\n\
[start]→[for (i = absent(); i < 3; i = i + 1)]─[true]→[continue]\n         │\n         [false]\n         ↓\n         [end]",
        ] {
            assert!(
                super::compile_with_options(invalid, &mut Vec::new(), None, true).is_err(),
                "existing function return and loop-scope restrictions must apply"
            );
        }
    }

    #[test]
    fn for_loop_calls_nested_user_functions_in_initialization_and_update() {
        let source = include_str!("../examples/for_nested_function_calls.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"1\n2\n6\n");
    }

    #[test]
    fn for_loop_condition_calls_function_and_preserves_loop_control() {
        let source = include_str!("../examples/for_function_condition.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n");

        let break_source = source.replace("[continue]", "[break]");
        let program =
            super::compile_with_options(&break_source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(1)
        );
        assert_eq!(output, b"0\n1\n");
    }

    #[test]
    fn for_loop_condition_predicate_resumes_function_once() {
        let source = include_str!("../examples/for_predicate_condition.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n2\n");
    }

    #[test]
    fn for_loop_comparison_condition_short_circuits_function_once() {
        let source = include_str!("../examples/for_comparison_condition.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n2\n");
    }

    #[test]
    fn for_loop_logical_condition_short_circuits_function_once() {
        let source = include_str!("../examples/for_logical_condition.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n2\n");
    }

    #[test]
    fn for_loop_logical_or_condition_resumes_only_when_needed() {
        let source = include_str!("../examples/for_logical_or_condition.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n1\n");
    }

    #[test]
    fn for_loop_mixed_logic_condition_resumes_and_short_circuits() {
        let source = include_str!("../examples/for_mixed_logic_condition.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n2\n1\n");
    }

    #[test]
    fn for_loop_negated_function_condition_resumes_once() {
        let source = include_str!("../examples/for_negated_function_condition.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n");
    }

    #[test]
    fn for_loop_false_function_condition_needs_no_caffeine() {
        let source = include_str!("../examples/for_false_function_condition_no_caffeine.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"1\n");
    }

    #[test]
    fn for_loop_true_function_condition_fails_after_side_effect_without_caffeine() {
        let source = include_str!("../examples/for_true_function_condition_no_caffeine.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        let error =
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false)
                .unwrap_err();
        assert!(error.1.contains("caffeine exhausted before for body"));
        assert_eq!(output, b"1\n");
    }

    #[test]
    fn for_loop_non_boolean_condition_error_precedes_caffeine_exhaustion() {
        let source = include_str!("../examples/for_non_boolean_function_condition_no_caffeine.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        let error =
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false)
                .unwrap_err();
        assert!(
            error
                .1
                .contains("condition requires a boolean value: keepGoing()"),
            "{error:?}"
        );
        assert_eq!(output, b"1\n");
    }

    #[test]
    fn for_loop_update_function_runs_before_caffeine_check() {
        let source = include_str!("../examples/for_update_function_before_caffeine_error.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        let error =
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false)
                .unwrap_err();
        assert!(error.1.contains("caffeine exhausted before for body"));
        assert_eq!(output, b"1\n2\n2\n");
    }

    #[test]
    fn for_loop_initializer_function_runs_before_zero_caffeine_check() {
        let source = include_str!("../examples/for_initializer_function_no_caffeine.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"1\n1\n");
    }

    #[test]
    fn for_loop_initializer_function_effect_precedes_caffeine_error() {
        let source = include_str!("../examples/for_initializer_function_before_caffeine_error.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        let error =
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false)
                .unwrap_err();
        assert!(error.1.contains("caffeine exhausted before for body"));
        assert_eq!(output, b"1\n");
    }

    #[test]
    fn for_loop_break_skips_update_function_and_next_caffeine() {
        let source = include_str!("../examples/for_break_skips_update_function.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n");
    }

    #[test]
    fn for_loop_break_restores_shadowed_shared_variable() {
        let source = include_str!("../examples/for_break_restores_shared_variable.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"99\n");
    }

    #[test]
    fn for_loop_condition_function_receives_loop_variable() {
        let source = include_str!("../examples/for_condition_function_loop_variable_argument.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n");
    }

    #[test]
    fn for_loop_condition_function_evaluates_nested_argument_calls_once() {
        let source = include_str!("../examples/for_condition_nested_function_arguments.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n3\n");
    }

    #[test]
    fn for_loop_condition_function_evaluates_default_calls_each_time() {
        let source = include_str!("../examples/for_condition_function_default_arguments.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n3\n");
    }

    #[test]
    fn for_loop_condition_explicit_argument_skips_default_call() {
        let source = include_str!("../examples/for_condition_explicit_argument_skips_default.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n0\n3\n3\n");
    }

    #[test]
    fn for_loop_condition_and_update_functions_receive_current_value() {
        let source = include_str!("../examples/for_condition_update_function_arguments.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n1\n3\n2\n");
    }

    #[test]
    fn nested_for_break_and_continue_target_the_active_outer_loop() {
        let source = include_str!("../examples/for_nested_break_update_scope.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\n0\n2\n");
    }

    #[test]
    fn nested_for_continue_runs_inner_update_before_outer() {
        let source = include_str!("../examples/for_nested_continue_update_scope.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"2\n4\n2\n4\n");
    }

    #[test]
    fn for_loop_logical_initialization_and_update_run_once_across_continue() {
        let source = "[☕ = 3]\n\
function initial_flag() returns\n\
[function start]→[web initial_calls = web initial_calls + 1]→[return true]\n\
function skipped_flag() returns\n\
[function start]→[web skipped_calls = web skipped_calls + 1]→[return true]\n\
function advance_flag() returns\n\
[function start]→[web update_calls = web update_calls + 1]→[return web update_calls < 3]\n\
function keep_going() returns\n\
[function start]→[web keep_going_calls = web keep_going_calls + 1]→[return true]\n\
";
        let setup = "[start]→[web initial_calls = 0]→[web skipped_calls = 0]→[web update_calls = 0]→[web keep_going_calls = 0]→";
        let loop_body = "[for (flag = (false) || (initial_flag()) || (skipped_flag()); flag; flag = (advance_flag()) && (keep_going()))]─[true]→[chirp(\"body\")]→[continue]";
        let branch_indent = " ".repeat(setup.chars().count() + 1);
        let source = format!(
            "{source}{setup}{loop_body}\n{branch_indent}│\n{branch_indent}[false]\n{branch_indent}↓\n{branch_indent}[chirp(web initial_calls)]→[chirp(web update_calls)]→[chirp(web keep_going_calls)]→[chirp(web skipped_calls)]→[end]"
        );
        let program = super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output, b"body\nbody\nbody\n1\n3\n2\n0\n",
            "initialization and update calls must run once per phase, continue must still update, and short-circuit calls must be skipped"
        );
        assert!(
            super::compile_with_options(&source, &mut Vec::new(), None, false).is_err(),
            "logical for assignments with function calls must remain experimental"
        );
    }

    #[test]
    fn for_loop_logical_function_calls_reject_non_boolean_returns() {
        let source = "[☕ = 0]\n\
function predicate() returns\n\
 [function start]→[return 1]\n";
        let loop_line = "[start]→[for (flag = (false) || (predicate()); flag; flag = (false) && (flag))]─[true]→[continue]";
        let branch_indent = " ".repeat("[start]→".chars().count() + 1);
        let source = format!(
            "{source}{loop_line}\n{branch_indent}│\n{branch_indent}[false]\n{branch_indent}↓\n{branch_indent}[end]"
        );
        let program = super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(
            error
                .1
                .contains("condition requires a boolean value: predicate()"),
            "{error:?}"
        );
    }

    #[test]
    fn for_loop_comparison_function_calls_run_once_and_short_circuit() {
        let prefix = "[start]→[web calls = 0]→";
        let loop_line = "[for (flag = next_value() == 1; flag; flag = next_value() == next_value())]─[true]→[chirp(flag)]→[continue]";
        let branch_indent = " ".repeat(prefix.chars().count() + 1);
        let source = format!(
            "[☕ = 1]\n\
function next_value() returns\n\
[function start]→[web calls = calls + 1]→[return calls]\n\
{prefix}{loop_line}\n\
{branch_indent}│\n\
{branch_indent}[false]\n\
{branch_indent}↓\n\
{branch_indent}[chirp(calls)]→[end]"
        );
        let program = super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"true\n3\n");

        let short_circuit = source.replace("[☕ = 1]", "[☕ = 0]").replace(
            "flag = next_value() == 1; flag; flag = next_value() == next_value()",
            "flag = next_value() == 0 == next_value(); flag; flag = calls == 0",
        );
        let program =
            super::compile_with_options(&short_circuit, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"1\n");

        for invalid in [
            source.replace("next_value() == 1", "missing_value() == 1"),
            source.replace("next_value() == 1", "next_value(true) == 1"),
            source.replace("next_value() == 1", "next_value() == flag"),
        ] {
            assert!(
                super::compile_with_options(&invalid, &mut Vec::new(), None, true).is_err(),
                "for-header comparison validation failed for: {invalid}"
            );
        }
        assert!(
            super::compile_with_options(&source, &mut Vec::new(), None, false).is_err(),
            "for-header function comparisons must remain experimental"
        );
    }

    #[test]
    fn for_loop_comparison_assignments_work_without_function_calls() {
        let prefix = "[start]→[calls = 0]→";
        let loop_line =
            "[for (flag = calls == 0; flag; flag = calls == 1)]─[true]→[chirp(flag)]→[continue]";
        let branch_indent = " ".repeat(prefix.chars().count() + 1);
        let source = format!(
            "[☕ = 1]\n\
{prefix}{loop_line}\n\
{branch_indent}│\n\
{branch_indent}[false]\n\
{branch_indent}↓\n\
{branch_indent}[chirp(calls)]→[end]"
        );
        let program = super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"true\n0\n");
    }

    #[test]
    fn for_loop_logical_expression_combines_comparison_and_boolean_calls() {
        let prefix = "[start]→[web calls = 0]→";
        let loop_line = "[for (flag = (next_number() == 1) && (is_enabled()); flag; flag = (false) || (next_number() == 4))]─[true]→[chirp(flag)]→[continue]";
        let branch_indent = " ".repeat(prefix.chars().count() + 1);
        let source = format!(
            "[☕ = 1]\n\
function next_number() returns\n\
[function start]→[web calls = calls + 1]→[return calls]\n\
function is_enabled() returns\n\
[function start]→[web calls = calls + 1]→[return true]\n\
{prefix}{loop_line}\n\
{branch_indent}│\n\
{branch_indent}[false]\n\
{branch_indent}↓\n\
{branch_indent}[chirp(calls)]→[end]"
        );
        let program = super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"true\n3\n");
    }

    #[test]
    fn for_loop_false_logical_initial_value_needs_no_caffeine() {
        let source = "[☕ = 0]\n\
[start]→[for (flag = (false) || (false); flag; flag = (true) && (flag))]─[true]→[chirp(\"unreachable\")]→[continue]\n         │\n         [false]\n         ↓\n         [end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert!(output.is_empty());
    }

    #[test]
    fn experimental_function_calls_work_inside_comparison_operands() {
        let source = include_str!(
            "../../drunkspider-prototype/examples/function_comparison_expressions.dso"
        );
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"true\nfalse\ntrue\nfalse\ntrue\n7\ntrue\n8\n");

        for invalid_source in [
            "[☕ = 0]\n\
[start]→[matched = 0 < absent() + 1 < 3]→[end]",
            "[☕ = 0]\n\
function empty()\n\
[function start]→[return]\n\
[start]→[matched = 0 < empty() + 1 < 3]→[end]",
            "[☕ = 0]\n\
function score() returns\n\
[function start]→[return 1]\n\
[start]→[matched = 0 < score(1) + 1 < 3]→[end]",
        ] {
            assert!(
                super::compile_with_options(invalid_source, &mut Vec::new(), None, true).is_err()
            );
        }
    }

    #[test]
    fn experimental_function_calls_work_inside_logical_expressions() {
        let source =
            include_str!("../../drunkspider-prototype/examples/function_logical_expressions.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"true\nfalse\ntrue\ntrue\nfalse\ntrue\n8\ntrue\ntrue\ntrue\n11\n"
        );

        for invalid_source in [
            "[☕ = 0]\n\
[start]→[matched = (absent()) && (true)]→[end]",
            "[☕ = 0]\n\
function empty()\n\
[function start]→[return]\n\
[start]→[matched = (empty()) && (true)]→[end]",
            "[☕ = 0]\n\
function flag() returns\n\
[function start]→[return true]\n\
[start]→[matched = (flag(1)) && (true)]→[end]",
        ] {
            assert!(
                super::compile_with_options(invalid_source, &mut Vec::new(), None, true).is_err()
            );
        }
    }

    #[test]
    fn experimental_functions_work_in_predicate_builtin_arguments() {
        let source =
            include_str!("../../drunkspider-prototype/examples/function_predicate_arguments.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"true\ntrue\nfalse\ntrue\ntrue\ntrue\ntrue\n6\n");

        for invalid_source in [
            "[☕ = 0]\n\
[start]→[if(containsText(\"x\", absent()))]─[true]→[end]\n\
        │\n\
        [false]\n\
        ↓\n\
        [end]",
            "[☕ = 0]\n\
function empty()\n\
[function start]→[return]\n\
[start]→[if(containsText(\"x\", empty()))]─[true]→[end]\n\
        │\n\
        [false]\n\
        ↓\n\
        [end]",
            "[☕ = 0]\n\
function marker(value) returns\n\
[function start]→[return value]\n\
[start]→[if(containsText(\"x\", marker()))]─[true]→[end]\n\
        │\n\
        [false]\n\
        ↓\n\
        [end]",
        ] {
            assert!(
                super::compile_with_options(invalid_source, &mut Vec::new(), None, true).is_err()
            );
        }
    }

    #[test]
    fn experimental_functions_can_return_another_functions_value_directly() {
        let source = include_str!("../examples/function_return_calls.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"42\n42\n42\nfalse\ntrue\n");
        assert!(super::compile_with_warnings(source, &mut Vec::new()).is_err());

        let undefined_call = "[☕ = 0]\n\
function relay(value) returns\n\
[function start]→[return missing(value)]\n\
[start]→[end]";
        assert!(super::compile_with_options(undefined_call, &mut Vec::new(), None, true).is_err());

        let nested_argument =
            include_str!("../../drunkspider-prototype/examples/nested_function_arguments.dso");
        let nested_program =
            super::compile_with_options(nested_argument, &mut Vec::new(), None, true).unwrap();
        let mut nested_output = Vec::new();
        assert_eq!(
            super::execute_with_camera(
                &nested_program,
                &mut nested_output,
                None,
                Path::new("<source>"),
                false
            ),
            Ok(0)
        );
        assert_eq!(nested_output, b"42\n3\n2\ntrue\nready\n5\ntrue\ntrue\n4\n");

        for invalid_nested in [
            "[☕ = 0]\n\
function echo(value) returns\n\
[function start]→[return value]\n\
function relay() returns\n\
[function start]→[return echo(absent())]\n\
[start]→[end]",
            "[☕ = 0]\n\
function notify()\n\
[function start]→[return]\n\
function echo(value) returns\n\
[function start]→[return value]\n\
function relay() returns\n\
[function start]→[return echo(notify())]\n\
[start]→[end]",
            "[☕ = 0]\n\
function echo(value) returns\n\
[function start]→[return value]\n\
function relay() returns\n\
[function start]→[return echo(echo())]\n\
[start]→[end]",
        ] {
            assert!(
                super::compile_with_options(invalid_nested, &mut Vec::new(), None, true).is_err()
            );
        }

        let invalid_negation = "[☕ = 0]\n\
function numeric() returns\n\
[function start]→[return 1]\n\
function invert() returns\n\
[function start]→[return !numeric()]\n\
[start]→[chirp(invert())]→[end]";
        let program =
            super::compile_with_options(invalid_negation, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("condition requires a boolean value"));
    }

    #[test]
    fn experimental_void_functions_return_to_their_callers() {
        let source = include_str!("../examples/void_functions.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"hello\nhello\ngoodbye\nafter\n");

        for (definition, usage, message) in [
            (
                "function value() returns\n[function start]→[return]",
                "[value()]",
                "requires a value",
            ),
            (
                "function value()\n[function start]→[return 1]",
                "[value()]",
                "return without a value",
            ),
            (
                "function notify()\n[function start]→[return]",
                "[web result = notify()]",
                "does not return a value",
            ),
            (
                "function notify()\n[function start]→[return]",
                "[chirp(notify())]",
                "does not return a value",
            ),
        ] {
            let source = format!("[☕ = 0]\n{definition}\n[start]→{usage}→[end]");
            let Err(error) = super::compile_with_options(&source, &mut Vec::new(), None, true)
            else {
                panic!("invalid void-function use should fail compilation: {usage}");
            };
            assert!(format!("{error:?}").contains(message), "{error:?}");
        }
    }

    #[test]
    fn experimental_string_function_values_keep_their_types() {
        let source = include_str!("../examples/string_function_values.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"Hello, Alice, Bob! Welcome!\ntrue\n42\ntrue\nfalse\nfalse\ntrue\ntrue\n"
        );

        let mixed_addition = "[☕ = 0]\n\
function mixed() returns\n\
[function start]→[return \"coffee\" + 1]\n\
[start]→[chirp(mixed())]→[end]";
        let program =
            super::compile_with_options(mixed_addition, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(
            error
                .1
                .contains("addition requires two numbers or two strings")
        );
    }

    #[test]
    fn experimental_split_join_and_string_list_length_match_python_semantics() {
        let source = include_str!("../../drunkspider-prototype/examples/split_join.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            "[\"a\", \"\", \"b\", \"\"]\na||b|\n4\n[\"a\", \"\", \"b\", \"\"]\n蜘-蛛\n[]\n[\"\"]\n\n"
                .as_bytes()
        );

        for (expression, message) in [
            ("split(42, \",\")", "split requires two strings"),
            ("join(\"text\", \",\")", "join requires a list of strings"),
            (
                "join(split(\"a\", \",\"), 42)",
                "join separator requires a string",
            ),
        ] {
            let source =
                format!("[☕ = 0]\n[start]→[value = {expression}]→[chirp(\"not reached\")]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(message), "{}", error.1);
        }

        for source in [
            "[☕ = 0]\n[start]→[chirp(split(\"a\"))]→[end]",
            "[☕ = 0]\n[start]→[chirp(join(split(\"a\", \",\")))]→[end]",
        ] {
            assert!(super::compile_with_options(source, &mut Vec::new(), None, true).is_err());
        }
        assert!(
            super::compile_with_options(
                "[☕ = 0]\n[start]→[split(\"a\", \",\")]→[end]",
                &mut Vec::new(),
                None,
                false,
            )
            .is_err()
        );
    }

    #[test]
    fn experimental_shared_lists_support_indexing_push_and_shallow_copy() {
        let source = include_str!("../../drunkspider-prototype/examples/shared_lists.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            "inserted\n[\"first\", \"changed\", \"b\", 42, \"tail\", \"function\"]\n[\"first\", true, \"b\", 42, \"tail\", \"function\"]\n[-2, 3, 3, 10]\n[10, 3, 3, -2]\n[\"a\", \"b\", \"b\", \"あ\"]\n[\"あ\", \"b\", \"b\", \"a\"]\n[]\n0\n-1\n1\n-1\n-1\n0\n0\n[[\"shared\"]]\n[[\"shared\"], <cycle>]\n"
                .as_bytes()
        );

        for (statement, message) in [
            ("value = items[\"0\"]", "list index requires an integer"),
            ("value = items[toNumber(\"-1\")]", "list index out of range"),
            ("value = items[2]", "list index out of range"),
            ("push(\"not a list\", 1)", "push requires a list"),
            ("insert(\"not a list\", 0, 1)", "insert requires a list"),
            ("insert(items, \"0\", 1)", "list index requires an integer"),
            (
                "insert(items, toNumber(\"-1\"), 1)",
                "list index out of range",
            ),
            ("insert(items, 2, 1)", "list index out of range"),
            (
                "value = removeAt(\"not a list\", 0)",
                "removeAt requires a list",
            ),
            (
                "value = removeAt(items, \"0\")",
                "list index requires an integer",
            ),
            (
                "value = removeAt(items, toNumber(\"-1\"))",
                "list index out of range",
            ),
            ("value = removeAt(items, 1)", "list index out of range"),
            ("sort(\"not a list\")", "sort requires a list"),
            ("find(\"not a list\", 1)", "find requires a list"),
            (
                "sortDescending(\"not a list\")",
                "sortDescending requires a list",
            ),
        ] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(message), "{}", error.1);
        }

        for name in ["sort", "sortDescending"] {
            for setup in [
                "[items[0] = true]→",
                "[items[0] = toNumber(\"1\")]→[push(items, \"x\")]→",
            ] {
                let source = format!(
                    "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→{setup}[{name}(items)]→[end]"
                );
                let program =
                    super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
                let error = super::execute_with_camera(
                    &program,
                    &mut Vec::new(),
                    None,
                    Path::new("<source>"),
                    false,
                )
                .unwrap_err();
                assert!(
                    error.1.contains(&format!(
                        "{name} requires a list containing only numbers or only strings"
                    )),
                    "{}",
                    error.1
                );
            }
        }

        for source in [
            "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[insert(items, 0)]→[end]",
            "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[insert(items, 0, 1, 2)]→[end]",
            "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[removeAt(items)]→[end]",
            "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[removeAt(items, 0, 1)]→[end]",
            "[☕ = 0]\n[start]→[sort()]→[end]",
            "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[sort(items, 1)]→[end]",
            "[☕ = 0]\n[start]→[sortDescending()]→[end]",
            "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[sortDescending(items, 1)]→[end]",
            "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[find(items)]→[end]",
            "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[find(items, 1, 2)]→[end]",
        ] {
            assert!(super::compile_with_options(source, &mut Vec::new(), None, true).is_err());
        }

        for (source, message) in [
            (
                "[☕ = 0]\n[start]→[items = \"text\"]→[items[0] = 3]→[end]",
                "indexed assignment requires a list",
            ),
            (
                "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[push(items, 1)]→[join(items, \",\")]→[end]",
                "join requires a list of strings",
            ),
            (
                "[☕ = 0]\n[start]→[copyList(\"text\")]→[end]",
                "copyList requires a list",
            ),
        ] {
            let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(message), "{}", error.1);
        }
    }

    #[test]
    fn experimental_string_indexing_returns_unicode_codepoints() {
        let source = include_str!("../../drunkspider-prototype/examples/string_indexing.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, "a\n蜘\n蛛\nz\n猫\n".as_bytes());

        for (expression, message) in [
            ("\"text\"[true]", "string index requires an integer"),
            ("\"text\"[toNumber(\"-1\")]", "string index out of range"),
            ("\"text\"[4]", "string index out of range"),
            ("1[0]", "indexing requires a string or list"),
        ] {
            let source = format!("[☕ = 0]\n[start]→[chirp({expression})]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(message), "{}", error.1);
        }
    }

    #[test]
    fn experimental_string_length_and_trim_values_match_python_semantics() {
        let source = include_str!("../examples/length_function_values.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"2\n3\n2\n6\ntrue\n");

        for invalid in [
            "[☕ = 0]\n[start]→[chirp(length())]→[end]",
            "[☕ = 0]\n[start]→[chirp(length(\"a\", \"b\"))]→[end]",
        ] {
            assert!(super::compile_with_options(invalid, &mut Vec::new(), None, true).is_err());
        }

        {
            let source = include_str!("../examples/trim_function_values.dso");
            let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
            let mut output = Vec::new();
            assert_eq!(
                super::execute_with_camera(
                    &program,
                    &mut output,
                    None,
                    Path::new("<source>"),
                    false
                ),
                Ok(0)
            );
            assert_eq!(
                output,
                "coffee\ntea\n\u{200B} x \u{200B}\ne\u{301}🕷️\n".as_bytes()
            );

            let whitespace = [
                0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0x85, 0xA0, 0x1680, 0x2000, 0x2001, 0x2002,
                0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200A, 0x2028, 0x2029,
                0x202F, 0x205F, 0x3000,
            ]
            .into_iter()
            .map(|codepoint| format!("\\u{{{codepoint:X}}}"))
            .collect::<String>();
            let all_whitespace = format!(
                "[☕ = 0]\n[start]→[chirp(trim(\"{whitespace}coffee{whitespace}\"))]→[end]"
            );
            let program =
                super::compile_with_options(&all_whitespace, &mut Vec::new(), None, true).unwrap();
            let mut output = Vec::new();
            assert_eq!(
                super::execute_with_camera(
                    &program,
                    &mut output,
                    None,
                    Path::new("<source>"),
                    false
                ),
                Ok(0)
            );
            assert_eq!(output, b"coffee\n");

            let excluded_codepoints = [0x1C, 0x1D, 0x1E, 0x1F, 0x180E, 0x200B, 0xFEFF];
            let non_whitespace = excluded_codepoints
                .into_iter()
                .map(|codepoint| format!("\\u{{{codepoint:X}}}"))
                .collect::<String>();
            let excluded = format!(
                "[☕ = 0]\n[start]→[chirp(trim(\" {non_whitespace} coffee {non_whitespace} \"))]→[end]"
            );
            let program =
                super::compile_with_options(&excluded, &mut Vec::new(), None, true).unwrap();
            let mut output = Vec::new();
            assert_eq!(
                super::execute_with_camera(
                    &program,
                    &mut output,
                    None,
                    Path::new("<source>"),
                    false
                ),
                Ok(0)
            );
            let excluded_chars = excluded_codepoints
                .into_iter()
                .map(|codepoint| char::from_u32(codepoint).expect("excluded codepoint is valid"))
                .collect::<String>();
            let expected = format!("{excluded_chars} coffee {excluded_chars}\n");
            assert_eq!(String::from_utf8(output).unwrap(), expected);

            for invalid in [
                "[☕ = 0]\n[start]→[chirp(trim())]→[end]",
                "[☕ = 0]\n[start]→[chirp(trim(\"a\", \"b\"))]→[end]",
            ] {
                assert!(super::compile_with_options(invalid, &mut Vec::new(), None, true).is_err());
            }

            let invalid_type = "[☕ = 0]\n[start]→[value = trim(42)]→[end]";
            let program =
                super::compile_with_options(invalid_type, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains("trim requires a string"));

            assert!(
                super::compile_with_warnings(
                    "[☕ = 0]\n[start]→[chirp(trim(\" coffee \"))]→[end]",
                    &mut Vec::new()
                )
                .is_err()
            );
        }

        let invalid_type = "[☕ = 0]\n[start]→[value = length(42)]→[end]";
        let program =
            super::compile_with_options(invalid_type, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("length requires a string"));

        assert!(
            super::compile_with_warnings(
                "[☕ = 0]\n[start]→[chirp(length(\"coffee\"))]→[end]",
                &mut Vec::new()
            )
            .is_err()
        );
    }

    #[test]
    fn experimental_to_string_converts_values_and_limits_unicode_codepoints() {
        let source = include_str!("../examples/to_string_function_values.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"42\ntrue\ncoffee\nfalse\ncoffee\nfalse\nfalse\n402\n"
        );

        for (input, expected) in [
            (
                format!("{}🕷z", "x".repeat(9_998)),
                format!("{}🕷z", "x".repeat(9_998)),
            ),
            (
                format!("{}🕷zz", "x".repeat(9_998)),
                format!("{}🕷…", "x".repeat(9_998)),
            ),
        ] {
            let source = format!("[☕ = 0]\n[start]→[chirp(toString(\"{input}\"))]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let mut output = Vec::new();
            assert_eq!(
                super::execute_with_camera(
                    &program,
                    &mut output,
                    None,
                    Path::new("<source>"),
                    false
                ),
                Ok(0)
            );
            assert_eq!(String::from_utf8(output).unwrap(), format!("{expected}\n"));
        }

        assert!(
            super::compile_with_options(
                "[☕ = 0]\n[start]→[chirp(toString())]→[end]",
                &mut Vec::new(),
                None,
                true
            )
            .is_err()
        );
        assert!(
            super::compile_with_warnings(
                "[☕ = 0]\n[start]→[chirp(toString(42))]→[end]",
                &mut Vec::new()
            )
            .is_err()
        );
    }

    #[test]
    fn experimental_case_mapping_uses_full_default_unicode_mappings() {
        let source = include_str!("../../drunkspider-prototype/examples/case_mapping.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            "STRASSE\nος\ni\u{307}\nFFI\nI\nE\u{301}\nstraße\n".as_bytes()
        );

        for (expression, message) in [
            ("toUpper(42)", "toUpper requires a string"),
            ("toLower(true)", "toLower requires a string"),
        ] {
            let source = format!("[☕ = 0]\n[start]→[value = {expression}]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(message), "{}", error.1);
        }

        for source in [
            "[☕ = 0]\n[start]→[chirp(toUpper())]→[end]",
            "[☕ = 0]\n[start]→[chirp(toLower(\"a\", \"b\"))]→[end]",
        ] {
            assert!(super::compile_with_options(source, &mut Vec::new(), None, true).is_err());
        }
        assert!(
            super::compile_with_options(
                "[☕ = 0]\n[start]→[value = toUpper(\"a\")]→[end]",
                &mut Vec::new(),
                None,
                false,
            )
            .is_err()
        );
    }

    #[test]
    fn experimental_find_last_searches_snapshot_with_structural_equality() {
        let source = include_str!("../../drunkspider-prototype/examples/find_last.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"2\n-1\n-1\n-1\n1\n1\n");

        let invalid_list = "[☕ = 0]\n[start]→[items = \"not a list\"]→[findLast(items, 1)]→[end]";
        let program =
            super::compile_with_options(invalid_list, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("findLast requires a list"));

        for statement in ["findLast(items)", "findLast(items, 1, 2)"] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }
    }

    #[test]
    fn experimental_contains_searches_with_structural_equality() {
        let source = include_str!("../../drunkspider-prototype/examples/contains.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"true\nfalse\nfalse\ntrue\nfalse\ntrue\ntrue\ntrue\n"
        );

        let invalid_list = "[☕ = 0]\n[start]→[items = \"not a list\"]→[contains(items, 1)]→[end]";
        let program =
            super::compile_with_options(invalid_list, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("contains requires a list"));

        for statement in ["contains(items)", "contains(items, 1, 2)"] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }
    }

    #[test]
    fn experimental_pop_returns_and_removes_last_value() {
        let source = include_str!("../../drunkspider-prototype/examples/pop.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"b\n[\"a\"]\n[\"n\", \"e\", \"s\", \"t\", \"e\", \"d\"]\n[\"a\"]\ntrue\n[\"a\"]\n"
        );

        for (statement, message) in [
            ("pop(\"not a list\")", "pop requires a list"),
            ("pop(items)", "pop requires a non-empty list"),
        ] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"\", \"\")]→[{statement}]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(message), "{statement}: {}", error.1);
        }

        for statement in ["pop()", "pop(items, 1)"] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }
    }

    #[test]
    fn experimental_shift_returns_and_removes_first_value() {
        let source = include_str!("../../drunkspider-prototype/examples/shift.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"a\n[\"b\"]\nb\n[42]\n42\n[[\"nested\"]]\n[\"nested\"]\n[]\n"
        );

        let disabled = "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[shift(items)]→[end]";
        assert!(super::compile_with_options(disabled, &mut Vec::new(), None, false).is_err());

        for (statement, message) in [
            ("shift(\"not a list\")", "shift requires a list"),
            ("shift(items)", "shift requires a non-empty list"),
        ] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"\", \"\")]→[{statement}]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(message), "{statement}: {}", error.1);
        }

        for statement in ["shift()", "shift(items, 1)"] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }
    }

    #[test]
    fn experimental_remove_value_removes_first_structural_match() {
        let source = include_str!("../../drunkspider-prototype/examples/remove_value.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"[\"a\", \"b\"]\n[\"a\", \"b\", [\"nested\"]]\n[\"a\", \"b\"]\n[\"a\", \"b\"]\n[\"b\"]\n"
        );

        let disabled =
            "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[removeValue(items, \"x\")]→[end]";
        assert!(super::compile_with_options(disabled, &mut Vec::new(), None, false).is_err());

        for (statement, message) in [
            (
                "removeValue(\"not a list\", \"x\")",
                "removeValue requires a list",
            ),
            (
                "removeValue(items, \"missing\")",
                "removeValue could not find a matching value",
            ),
        ] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(message), "{statement}: {}", error.1);
        }

        for statement in ["removeValue(items)", "removeValue(items, 1, 2)"] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }
    }

    #[test]
    fn experimental_reverse_mutates_shared_list_in_place() {
        let source = include_str!("../../drunkspider-prototype/examples/reverse.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"[\"c\", \"b\", \"a\"]\n[[\"nested\"], \"a\", \"b\", \"c\"]\n[]\n"
        );

        let disabled = "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[reverse(items)]→[end]";
        assert!(super::compile_with_options(disabled, &mut Vec::new(), None, false).is_err());

        let invalid_list = "[☕ = 0]\n[start]→[reverse(\"not a list\")]→[end]";
        let program =
            super::compile_with_options(invalid_list, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("reverse requires a list"));

        for statement in ["reverse()", "reverse(items, \"extra\")"] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }
    }

    #[test]
    fn experimental_clear_empties_shared_list_in_place() {
        let source = include_str!("../../drunkspider-prototype/examples/clear.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"[]\n[[\"nested\"]]\n[]\n[]\n");

        let disabled = "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[clear(items)]→[end]";
        assert!(super::compile_with_options(disabled, &mut Vec::new(), None, false).is_err());

        let invalid_list = "[☕ = 0]\n[start]→[clear(\"not a list\")]→[end]";
        let program =
            super::compile_with_options(invalid_list, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("clear requires a list"));

        for statement in ["clear()", "clear(items, \"extra\")"] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }
    }

    #[test]
    fn experimental_list_literals_support_nested_value_expressions() {
        let source = include_str!("../../drunkspider-prototype/examples/list_literals.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"[]\n[3, \"coffee\", true, [[2, 3], []], 2, 2, 1]\n[2, 3]\ntrue\n[2, 3]\n3\n[6, 7]\n"
        );

        let disabled = "[☕ = 0]\n[start]→[items = []]→[end]";
        assert!(super::compile_with_options(disabled, &mut Vec::new(), None, false).is_err());

        for expression in ["[, 1]", "[1,]", "[1,,2]"] {
            let source = format!("[☕ = 0]\n[start]→[items = {expression}]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }
    }

    #[test]
    fn experimental_unshift_adds_values_to_shared_list_front() {
        let source = include_str!("../../drunkspider-prototype/examples/unshift.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"[\"front\", \"a\", \"b\"]\n[42, \"front\", \"a\", \"b\"]\n[true]\n[[\"nested\"], 42, \"front\", \"a\", \"b\"]\n"
        );

        let disabled = "[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[unshift(items, 1)]→[end]";
        assert!(super::compile_with_options(disabled, &mut Vec::new(), None, false).is_err());

        let invalid_list = "[☕ = 0]\n[start]→[unshift(\"not a list\", 1)]→[end]";
        let program =
            super::compile_with_options(invalid_list, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("unshift requires a list"));

        for statement in ["unshift(items)", "unshift(items, 1, 2)"] {
            let source =
                format!("[☕ = 0]\n[start]→[items = split(\"x\", \"\")]→[{statement}]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }
    }

    #[test]
    fn experimental_normalize_nfc_uses_unicode_18_and_preserves_input() {
        let source = include_str!("../../drunkspider-prototype/examples/normalize_nfc.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, "é\n2\n1\nÅ\n가\nÀ\u{315}\nﬃ\n".as_bytes());

        let invalid_type = "[☕ = 0]\n[start]→[value = normalizeNFC(42)]→[chirp(value)]→[end]";
        let program =
            super::compile_with_options(invalid_type, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("normalizeNFC requires a string"));

        let disabled = "[☕ = 0]\n[start]→[value = normalizeNFC(\"a\")]→[end]";
        assert!(super::compile_with_options(disabled, &mut Vec::new(), None, false).is_err());
    }

    #[test]
    fn experimental_replace_replaces_non_overlapping_matches_without_mutating_input() {
        let source = include_str!("../examples/replace_function_values.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            "coffee coffee\nfirst coffee\nba\naa\ncoee\na+b\neX\ne\u{301}\ncoffee\nfly fly\n"
                .as_bytes()
        );

        for arguments in [
            "\"a\", \"\", \"b\"",
            "\"\", \"\", \"\"",
            "\"a\", \"\", missing",
        ] {
            let source = format!("[☕ = 0]\n[start]→[result = replace({arguments})]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains("replace old must not be empty"));
        }

        for arguments in ["42, \"a\", \"b\"", "\"a\", 42, \"b\"", "\"a\", \"b\", true"] {
            let source = format!("[☕ = 0]\n[start]→[result = replace({arguments})]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains("replace requires three strings"));
        }

        for arguments in ["\"a\", \"b\"", "\"a\", \"b\", \"c\", \"d\""] {
            let source = format!("[☕ = 0]\n[start]→[chirp(replace({arguments}))]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }

        assert!(
            super::compile_with_warnings(
                "[☕ = 0]\n[start]→[chirp(replace(\"a\", \"a\", \"b\"))]→[end]",
                &mut Vec::new()
            )
            .is_err()
        );
    }

    #[test]
    fn experimental_substring_slices_codepoints_and_clamps_large_indices() {
        let source = include_str!("../examples/substring_function_values.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, "off\noff\n🕷\n\n\ncoffee\n".as_bytes());

        for arguments in ["\"coffee\", 1", "\"coffee\", 1, 2, 3"] {
            let source = format!("[☕ = 0]\n[start]→[chirp(substring({arguments}))]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }

        for (arguments, message) in [
            ("42, 0, 1", "substring requires a string"),
            ("\"abc\", true, 1", "substring start requires an integer"),
            ("\"abc\", 0, false", "substring end requires an integer"),
        ] {
            let source = format!("[☕ = 0]\n[start]→[value = substring({arguments})]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(message));
        }

        assert!(matches!(
            super::substring_index(super::RuntimeValue::Integer("-1".into()), true),
            Err(super::ValueError::SubstringStartMustBeNonnegative)
        ));
        assert!(matches!(
            super::substring_index(super::RuntimeValue::Integer("-1".into()), false),
            Err(super::ValueError::SubstringEndMustBeNonnegative)
        ));
        assert_eq!(
            super::substring_index(super::RuntimeValue::Integer("-0".into()), true).unwrap(),
            0
        );

        assert!(
            super::compile_with_warnings(
                "[☕ = 0]\n[start]→[chirp(substring(\"coffee\", 1, 4))]→[end]",
                &mut Vec::new()
            )
            .is_err()
        );
    }

    #[test]
    fn experimental_numeric_conversion_functions_support_signed_values() {
        let source = include_str!("../examples/numeric_conversion_functions.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"-42\n0\n42\ntrue\nfalse\nfalse\n8\n-50\n50\n-7\n1234567890123456789012345678901234\n0\n"
        );

        for value in [
            "",
            " 42",
            "42 ",
            "00",
            "042",
            "+042",
            "-042",
            "+",
            "-",
            "1_0",
            "1.0",
            "1e2",
            "٤٢",
            "12345678901234567890123456789012345",
        ] {
            let source = format!(
                "[☕ = 0]\n[start]→[valid = canConvertToNumber(\"{value}\")]→[chirp(valid)]→[end]"
            );
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let mut output = Vec::new();
            assert_eq!(
                super::execute_with_camera(
                    &program,
                    &mut output,
                    None,
                    Path::new("<source>"),
                    false
                ),
                Ok(0),
                "value {value:?}"
            );
            assert_eq!(output, b"false\n", "value {value:?}");

            let source = format!("[☕ = 0]\n[start]→[value = toNumber(\"{value}\")]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(
                error
                    .1
                    .contains("toNumber requires a number or supported integer text")
            );
        }

        for name in ["toNumber", "canConvertToNumber"] {
            for arguments in ["", "1, 2"] {
                let source = format!("[☕ = 0]\n[start]→[result = {name}({arguments})]→[end]");
                assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
            }
        }

        for (condition, expected) in [
            ("toNumber(\"-42\") < 0", "yes\n"),
            ("toNumber(\"-50\") < toNumber(\"-42\")", "yes\n"),
            ("toNumber(\"-42\") < toNumber(\"-50\")", "no\n"),
        ] {
            let negative_condition = format!(
                r#"[☕ = 0]
[start]→[if({condition})]─[true]→[chirp("yes")]→[end]
        │
        [false]
        ↓
        [chirp("no")]→[end]"#
            );
            let program =
                super::compile_with_options(&negative_condition, &mut Vec::new(), None, true)
                    .unwrap();
            let mut output = Vec::new();
            assert_eq!(
                super::execute_with_camera(
                    &program,
                    &mut output,
                    None,
                    Path::new("<source>"),
                    false
                ),
                Ok(0)
            );
            assert_eq!(output, expected.as_bytes());
        }
    }

    #[test]
    fn experimental_text_predicates_work_as_values_and_conditions() {
        let source = include_str!("../examples/text_predicate_function_values.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(
            output,
            b"true\ntrue\ntrue\nfalse\ntrue\ntrue\n3\n6\n1\n3\n-1\n3\n"
        );

        let direct_condition = r#"[☕ = 0]
[start]→[if(containsText("coffee", "fee"))]─[true]→[chirp("yes")]→[end]
        │
        [false]
        ↓
        [chirp("no")]→[end]"#;
        let program =
            super::compile_with_options(direct_condition, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"yes\n");

        let short_circuit = "[☕ = 0]\n\
[start]→[chirp((false) && (containsText(42, \"x\")))]→[end]";
        let program =
            super::compile_with_options(short_circuit, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"false\n");

        for (name, arguments) in [
            ("containsText", "\"coffee\""),
            ("startsWith", "\"coffee\", \"c\", \"extra\""),
            ("endsWith", "\"coffee\""),
            ("findText", "\"coffee\""),
            ("findTextLast", "\"coffee\", \"fee\", \"extra\""),
        ] {
            let source = format!("[☕ = 0]\n[start]→[chirp({name}({arguments}))]→[end]");
            assert!(super::compile_with_options(&source, &mut Vec::new(), None, true).is_err());
        }

        for (name, arguments) in [
            ("containsText", "42, \"x\""),
            ("startsWith", "\"x\", true"),
            ("endsWith", "\"x\", 1"),
            ("findText", "42, \"x\""),
            ("findTextLast", "\"x\", false"),
        ] {
            let source = format!("[☕ = 0]\n[start]→[result = {name}({arguments})]→[end]");
            let program =
                super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert!(error.1.contains(&format!("{name} requires two strings")));
        }

        assert!(
            super::compile_with_warnings(
                "[☕ = 0]\n[start]→[chirp(containsText(\"coffee\", \"fee\"))]→[end]",
                &mut Vec::new()
            )
            .is_err()
        );
    }

    #[test]
    fn experimental_functions_can_return_comparison_results() {
        let source = include_str!("../examples/function_comparison_returns.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"true\nfalse\ntrue\ntrue\ntrue\n");
        assert!(super::compile_with_warnings(source, &mut Vec::new()).is_err());

        let invalid_source = "[☕ = 0]\n\
function compare(value) returns\n\
[function start]→[return missing > value]\n\
[start]→[result = compare(1)]→[end]";
        let program =
            super::compile_with_options(invalid_source, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("undefined variable: missing"));
    }

    #[test]
    fn experimental_numeric_function_arguments_and_returns_support_addition_chains() {
        let chirp_without_flag = "[☕ = 0]\n[start]→[chirp(1 + 2)]→[end]";
        assert!(super::compile_with_warnings(chirp_without_flag, &mut Vec::new()).is_err());

        let source = "[☕ = 0]\n\
function add(left, right) returns\n\
[function start]→[return left + (right + 1)]\n\
[start]→[chirp(1 + (2 + 3))]→[answer = add(20 + (1 + 1), 18 + 1)]→\
[chirp(answer)]→[end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false,),
            Ok(0)
        );
        assert_eq!(output, b"6\n42\n");
    }

    #[test]
    fn experimental_numeric_functions_resolve_explicit_shared_reads() {
        let source = "[☕ = 0]\n\
function inspect(count) returns\n\
[function start]→[chirp(count)]→[chirp(web   count)]→[return web count + count]\n\
[start]→[web count = 10]→[answer = inspect(web count + 10)]→[chirp(answer)]→\
[chirp(web count)]→[end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false,),
            Ok(0)
        );
        assert_eq!(output, b"20\n10\n30\n10\n");

        let variables = std::collections::HashMap::from([(
            "count".into(),
            super::RuntimeValue::Integer("20".into()),
        )]);
        let globals = std::collections::HashMap::from([(
            "count".into(),
            super::RuntimeValue::Integer("10".into()),
        )]);
        let condition = super::parse_condition("(web count + 1) < (count + 2)", true).unwrap();
        assert!(super::evaluate_condition_with_globals(&condition, &variables, &globals).unwrap());

        let prefix = "[function start]→";
        let indent = " ".repeat(prefix.chars().count());
        let condition_source = format!(
            "[☕ = 0]\nfunction choose(count) returns\n{prefix}[if((web count + 1) < (count + 2))]─[true]→[return web count]\n\
             {indent}│\n{indent}[false]\n{indent}↓\n{indent}[return count]\n\
             [start]→[web count = 10]→[answer = choose(20)]→[chirp(answer)]→\
             [answer = choose(5)]→[chirp(answer)]→[end]"
        );
        let program =
            super::compile_with_options(&condition_source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false,),
            Ok(0)
        );
        assert_eq!(output, b"10\n5\n");

        let missing_shared = "[☕ = 0]\n\
function inspect(count) returns\n\
[function start]→[return web count]\n\
[start]→[answer = inspect(20)]→[chirp(answer)]→[end]";
        let program =
            super::compile_with_options(missing_shared, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("requires an initialized shared variable"));
    }

    #[test]
    fn experimental_numeric_functions_support_trailing_integer_defaults() {
        let source = "[☕ = 0]\n\
function add(n, amount = 1) returns\n\
[function start]→[return n + amount]\n\
function pair(a = web base, b = a + 1 + (2 + 3)) returns\n\
[function start]→[return a + b]\n\
[start]→[web base = 10]→[answer = add(20)]→[chirp(answer)]→\
[answer = add(20, 22)]→[chirp(answer)]→\
[answer = pair()]→[chirp(answer)]→[answer = pair(10)]→[chirp(answer)]→\
[answer = pair(10, 2)]→[chirp(answer)]→[web base = 20]→\
[answer = pair()]→[chirp(answer)]→[end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false,),
            Ok(0)
        );
        assert_eq!(output, b"21\n42\n26\n26\n12\n46\n");

        for (call, expected) in [
            ("add()", "function add expects 1 to 2 arguments; got 0"),
            (
                "add(20, 21, 22)",
                "function add expects 1 to 2 arguments; got 3",
            ),
        ] {
            let source = format!(
                "[☕ = 0]\nfunction add(n, amount = 1) returns\n\
                 [function start]→[return n + amount]\n\
                 [start]→[answer = {call}]→[end]"
            );
            let error = match super::compile_with_options(&source, &mut Vec::new(), None, true) {
                Err(error) => error,
                Ok(_) => panic!("invalid argument count unexpectedly compiled"),
            };
            assert!(
                format!("{error:?}").contains(expected),
                "unexpected error: {error:?}"
            );
        }

        assert!(
            super::parse_function_declaration("function bad(amount = 1, n) returns", 2).is_err()
        );
        assert!(
            super::parse_function_declaration("function bad(amount = amount) returns", 2).is_err()
        );
        assert!(
            super::parse_function_declaration("function bad(amount = later, later = 1) returns", 2)
                .is_err()
        );
        assert!(
            super::parse_function_declaration("function good(amount = shared) returns", 2).is_ok()
        );
        assert!(
            super::parse_function_declaration("function bad(amount = (1 + 2) returns", 2).is_err()
        );
        assert!(
            super::parse_function_declaration("function bad(amount = 1 + 2)) returns", 2).is_err()
        );
        let nested = format!(
            "function bad(amount = {}1{}) returns",
            "(".repeat(super::MAX_EXPRESSION_NESTING_DEPTH + 1),
            ")".repeat(super::MAX_EXPRESSION_NESTING_DEPTH + 1),
        );
        assert!(super::parse_function_declaration(&nested, 2).is_err());
    }

    #[test]
    fn experimental_function_defaults_allow_pure_builtin_calls() {
        let source =
            include_str!("../../drunkspider-prototype/examples/builtin_function_defaults.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"true\ncoftea66\ntrue\ncoftea66\n");

        for invalid_source in [
            "[☕ = 0]\n\
function describe(text = length(later), later = \"x\") returns\n\
[function start]→[return text]\n[start]→[end]",
            "[☕ = 0]\n\
function describe(text = length()) returns\n\
[function start]→[return text]\n[start]→[end]",
            "[☕ = 0]\n\
function inner() returns\n\
[function start]→[return \"x\"]\n\
function outer(value = inner(1)) returns\n\
[function start]→[return value]\n[start]→[end]",
        ] {
            assert!(
                super::compile_with_options(invalid_source, &mut Vec::new(), None, true).is_err()
            );
        }
    }

    #[test]
    fn experimental_function_defaults_allow_user_defined_calls() {
        let source =
            include_str!("../../drunkspider-prototype/examples/function_call_defaults.dso");
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"6\n10\n7\n4\nab\nab\nd\nabcd\n");

        for invalid_source in [
            "[☕ = 0]\n\
function outer(value = missing()) returns\n\
[function start]→[return value]\n\
[start]→[end]",
            "[☕ = 0]\n\
function inner(value) returns\n\
[function start]→[return value]\n\
function outer(value = inner()) returns\n\
[function start]→[return value]\n\
[start]→[end]",
            "[☕ = 0]\n\
function inner()\n\
[function start]→[return]\n\
function outer(value = inner()) returns\n\
[function start]→[return value]\n\
[start]→[end]",
            "[☕ = 0]\n\
function inner() returns\n\
[function start]→[return 1]\n\
function outer(value = inner() == 1) returns\n\
[function start]→[return value]\n\
[start]→[end]",
            "[☕ = 0]\n\
function inner(value) returns\n\
[function start]→[return value]\n\
function outer(value = inner(later), later = 1) returns\n\
[function start]→[return value]\n\
[start]→[end]",
            "[☕ = 0]\n\
function inner() returns\n\
[function start]→[return \"x\"]\n\
function outer(value = toString(inner(1))) returns\n\
[function start]→[return value]\n\
[start]→[end]",
            "[☕ = 0]\n\
function inner()\n\
[function start]→[return]\n\
function outer(value = toString(inner())) returns\n\
[function start]→[return value]\n\
[start]→[end]",
        ] {
            assert!(
                super::compile_with_options(invalid_source, &mut Vec::new(), None, true).is_err()
            );
        }

        let omitted_source = source.replace("lazy(7)", "lazy()");
        let omitted =
            super::compile_with_options(&omitted_source, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &omitted,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("undefined variable: missing"));
    }

    #[test]
    fn experimental_default_shared_reference_ignores_parameter_shadowing() {
        let source = "[☕ = 0]\n\
function choose(value = 🕸 amount, amount = 1) returns\n\
[function start]→[return value + amount]\n\
[start]→[web amount = 9]→[answer = choose()]→[chirp(answer)]→[end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false,),
            Ok(0)
        );
        assert_eq!(output, b"10\n");

        let source = "[☕ = 0]\n\
function read(value = web missing) returns\n\
[function start]→[return value]\n\
[start]→[answer = read()]→[end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(
            error
                .1
                .contains("\":2:23: error: [raw] \"undefined variable: missing\""),
            "{}",
            error.1
        );
        assert!(
            error
                .1
                .contains("evaluating the default value of parameter value in function read")
        );
    }

    #[test]
    fn experimental_default_unqualified_shared_values_ignore_caller_and_local_scopes() {
        let source = include_str!(
            "../../compat-tests/experimental-functions-v05-default-scope-isolation/program.dso"
        );
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"4\n77\n3\n4\n");
    }

    #[test]
    fn experimental_numeric_function_recursion_uses_the_python_depth_limit() {
        std::thread::Builder::new()
            .stack_size(8 * 1024 * 1024)
            .spawn(|| {
                let source = "[☕ = 0]\n\
function recur(n) returns\n\
[function start]→[value = recur(n)]→[return value]\n\
[start]→[answer = recur(0)]→[end]";
                let program =
                    super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
                let error = super::execute_with_camera(
                    &program,
                    &mut Vec::new(),
                    None,
                    Path::new("<source>"),
                    false,
                )
                .unwrap_err();
                assert_eq!(error.0, 1);
                assert!(error.1.contains(":3:18: error:"));
                assert!(error.1.contains("function call depth exceeds 256"));
            })
            .unwrap()
            .join()
            .unwrap();
    }

    #[test]
    fn experimental_display_coordinates_count_wide_box_cells() {
        let source = format!(
            "[☕ = 0]\n[start]→[chirp(\"漢\")]\n{}↓\n{}[end]",
            " ".repeat(20),
            " ".repeat(20),
        );
        let legacy_error = match super::compile(&source) {
            Err(error) => error,
            Ok(_) => panic!("legacy coordinates unexpectedly accepted the vertical path"),
        };
        assert!(
            legacy_error.contains("Unicode cell alignment"),
            "{legacy_error}"
        );

        let measure = |text: &str| Ok(test_segments(text, Some('漢')));
        let program =
            super::compile_with_display_width(&source, &mut Vec::new(), Some(&measure)).unwrap();
        let mut output = Vec::new();
        super::execute(&program, &mut output).unwrap();
        assert_eq!(output, "漢\n".as_bytes());
    }

    #[test]
    fn unknown_display_width_preserves_codepoints_without_source_context() {
        let source = "[☕ = 0]\n[start]→[chirp(\"🏴\u{e0067}\u{e0062}\")]→[end]";
        let mut warnings = Vec::new();
        let error = super::compile_with_display_width(
            source,
            &mut warnings,
            Some(&|text: &str| {
                if text.contains('🏴') {
                    Err("unsupported cluster".into())
                } else {
                    Ok(test_segments(text, None))
                }
            }),
        )
        .err()
        .expect("expected an unknown display width diagnostic");
        let super::CompileError::Map(super::map::MapError::Connections(diagnostics)) = error else {
            panic!("expected an unknown display width diagnostic");
        };
        assert_eq!(diagnostics.len(), 1);
        let diagnostic = &diagnostics[0];
        let rendered = super::render_diagnostic(
            std::path::Path::new("source.dso"),
            diagnostic.row,
            diagnostic.column,
            None,
            "error",
            &diagnostic.message,
            &diagnostic.hint,
        );
        assert!(rendered.contains(":2:9: error:"), "{rendered}");
        assert!(rendered.contains("U+1F3F4 U+E0067 U+E0062"), "{rendered}");
        assert!(!rendered.contains("  2 | "), "{rendered}");
        assert!(!rendered.contains(">>"), "{rendered}");
        assert!(!rendered.contains("source context omitted"), "{rendered}");
    }

    #[test]
    fn unknown_display_width_reports_only_typed_failed_cluster() {
        let source = "[☕ = 0]\n[start]→[chirp(\"漢A\")]→[end]";
        let mut warnings = Vec::new();
        let error = super::compile_with_display_width(
            source,
            &mut warnings,
            Some(&|text: &str| {
                if text.contains("漢A") {
                    Err(crate::unicode_width::ClusterWidthError::new(
                        "A",
                        "unexpected East Asian Width: invalid",
                    ))
                } else {
                    Ok(test_segments(text, None))
                }
            }),
        )
        .err()
        .expect("expected an unknown display width diagnostic");
        let super::CompileError::Map(super::map::MapError::Connections(diagnostics)) = error else {
            panic!("expected an unknown display width diagnostic");
        };
        assert_eq!(diagnostics.len(), 1);
        assert_eq!((diagnostics[0].row, diagnostics[0].column), (2, 9));
        assert_eq!(
            diagnostics[0].message,
            "cannot determine display width for instruction box (U+0041): \
             unexpected East Asian Width: invalid"
        );
    }

    #[test]
    fn unknown_display_width_codepoint_list_is_bounded_and_ordered() {
        let source = format!(
            "[☕ = 0]\n[start]→[chirp(\"{}\")]→[end]",
            "\u{e000}".repeat(10)
        );
        let mut warnings = Vec::new();
        let error = super::compile_with_display_width(
            &source,
            &mut warnings,
            Some(&|text: &str| {
                if text.contains('\u{e000}') {
                    Err("unsupported cluster".into())
                } else {
                    Ok(test_segments(text, None))
                }
            }),
        )
        .err()
        .expect("expected an unknown display width diagnostic");
        let super::CompileError::Map(super::map::MapError::Connections(diagnostics)) = error else {
            panic!("expected an unknown display width diagnostic");
        };
        assert_eq!(diagnostics.len(), 1);
        assert_eq!(
            diagnostics[0].message,
            format!(
                "cannot determine display width for instruction box \
                 (U+005B U+0063 U+0068 U+0069 U+0072 U+0070 U+0028 U+0022 {} \
                 ... (+5 more)): unsupported cluster",
                ["U+E000"; 8].join(" ")
            )
        );
    }

    #[test]
    fn unknown_display_width_reports_unicode_category_reason() {
        for (character, reason) in [
            ("\u{378}", "unassigned code point U+0378"),
            ("\u{e000}", "private-use code point U+E000"),
            ("\u{fdd0}", "noncharacter U+FDD0"),
            (
                "\u{378}\u{fe0f}",
                "unassigned code point U+0378; undefined variation U+0378 U+FE0F",
            ),
        ] {
            let source = format!("[☕ = 0]\n[start]→[chirp(\"{character}\")]→[end]");
            let mut warnings = Vec::new();
            let error = super::compile_with_display_width(
                &source,
                &mut warnings,
                Some(&|text: &str| {
                    if text.contains(character) {
                        Err(reason.into())
                    } else {
                        Ok(test_segments(text, None))
                    }
                }),
            )
            .err()
            .expect("expected an unknown display width diagnostic");
            let super::CompileError::Map(super::map::MapError::Connections(diagnostics)) = error
            else {
                panic!("expected an unknown display width diagnostic");
            };
            assert_eq!(diagnostics.len(), 1);
            assert_eq!((diagnostics[0].row, diagnostics[0].column), (2, 9));
            assert!(diagnostics[0].message.contains(reason));
            for ch in character.chars() {
                assert!(
                    diagnostics[0]
                        .message
                        .contains(&format!("U+{:04X}", ch as u32))
                );
            }
        }
    }

    #[test]
    fn spidercam_display_mode_notice_is_shown_once() {
        let program = super::compile("[☕ = 0]\n[start]→[chirp(1)]→[end]").unwrap();
        let mut output = Vec::new();
        let mut observations = Vec::new();
        let mut input = std::io::Cursor::new(Vec::<u8>::new());
        let mut camera = super::SpiderCam {
            output: &mut observations,
            input: &mut input,
            step: false,
            step_count: 0,
            display_mode_notice_pending: true,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        assert_eq!(
            super::execute_with_camera(
                &program,
                &mut output,
                Some(&mut camera),
                std::path::Path::new("source.dso"),
                false,
            )
            .unwrap(),
            0
        );
        let transcript = String::from_utf8(observations).unwrap();
        assert_eq!(
            transcript
                .matches("[SpiderCam] Note: display coordinates use experimental width data;")
                .count(),
            1
        );
        assert!(transcript.contains("terminal rendering may differ"));
        assert_eq!(output, b"1\n");
    }

    #[test]
    fn compiles_vertical_with_escapes_and_padding() {
        let source = "\u{feff}[☕ = 0]\r\n// comment\r\n[start]  \r\n↓ \r\n[chirp(\"🕷\\n\\\"\")] \r\n↓\r\n[end]\r\n// end\r\n";
        assert_eq!(text_outputs(source), ["🕷\n\""]);
    }

    #[test]
    fn handles_bom_crlf_comments_and_escapes() {
        let source =
            "\u{feff}[☕ = 00010]\r\n// comment\r\n[start]→[chirp(\"🕷\\n\\t\\\\\\\"\")]→[end]\r\n";
        assert_eq!(text_outputs(source), ["🕷\n\t\\\""]);
    }

    #[test]
    fn handles_unicode_escapes_and_python_spacing() {
        let source = include_str!("../tests/fixtures/unicode_escapes.dso");
        assert_eq!(text_outputs(source), ["🕷 ☕ \u{10ffff}"]);
        assert_eq!(
            text_outputs("[☕  =  0 ]\n[start]→[chirp(\"\\u{0}\\u{D7ff}\\u{E000}\")]→[end]"),
            ["\0\u{d7ff}\u{e000}"]
        );
    }

    #[test]
    fn compiles_multiple_chirps_without_splitting_string_contents() {
        let source = include_str!("../tests/fixtures/multiple_chirps.dso");
        assert_eq!(text_outputs(source), ["first", "→[end]", "", "last"]);
    }

    #[test]
    fn compiles_multiple_vertical_chirps() {
        let source = include_str!("../tests/fixtures/multiple_vertical.dso");
        assert_eq!(text_outputs(source), ["first", "↓[end]", "", "last"]);
    }

    #[test]
    fn compiles_assignments_and_variable_reads() {
        let source = include_str!("../../compat-tests/materials/straight.dso");
        assert_eq!(
            compile(source).unwrap(),
            [
                Instruction::Assign(
                    "count".into(),
                    Expression::Value(Value::Integer("0".into())),
                    true,
                    false
                ),
                Instruction::ChirpValue(Expression::Value(Value::Variable("count".into())))
            ]
        );
        let source =
            "[☕ = 0]\n[start]→[web n = 0001234567890123456789012345678901234]→[chirp(n)]→[end]";
        assert_eq!(
            compile(source).unwrap()[0],
            Instruction::Assign(
                "n".into(),
                Expression::Value(Value::Integer("1234567890123456789012345678901234".into())),
                true,
                false
            )
        );
    }

    #[test]
    fn validates_local_declarations_and_shadows_shared_values_before_initialization() {
        for (source, expected) in [
            (
                "[☕ = 0]\n[start]→[local value = 1]→[local value = 2]→[end]",
                "duplicate local declaration: value",
            ),
            (
                "[☕ = 0]\nfunction read(value) returns\n[function start]→[local value = 1]→[return value]\n[start]→[answer = read(1)]→[end]",
                "local name conflicts with a parameter or reserved name: value",
            ),
        ] {
            let error = super::compile_with_options(source, &mut Vec::new(), None, true)
                .err()
                .unwrap();
            let error = format!("{error:?}");
            assert!(error.contains(expected), "{error}");
        }

        let source = "[☕ = 0]\n\
function read_before_local() returns\n\
[function start]→[chirp(value)]→[local value = 1]→[return value]\n\
[start]→[web value = 100]→[answer = read_before_local()]→[end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("undefined variable: value"), "{}", error.1);
    }

    #[test]
    fn collects_automatic_local_and_shared_names_statically() {
        let automatic = super::compile_with_options(
            include_str!("../examples/automatic_local_functions.dso"),
            &mut Vec::new(),
            None,
            true,
        )
        .unwrap();
        assert!(automatic.local_names.contains("temp"));
        assert!(!automatic.shared_names.contains("temp"));
        let outer = &automatic.functions["outer"].program;
        assert!(outer.automatic_local_names.contains("temp"));
        assert!(outer.automatic_local_names.contains("answer"));
        assert!(
            automatic.functions["inner"]
                .program
                .automatic_local_names
                .contains("temp")
        );

        let shared = super::compile_with_options(
            include_str!("../examples/main_assignment_shared_names.dso"),
            &mut Vec::new(),
            None,
            true,
        )
        .unwrap();
        assert!(shared.shared_names.contains("count"));
        assert!(
            !shared.functions["assign_count"]
                .program
                .automatic_local_names
                .contains("count")
        );
        assert!(
            !shared.functions["increment_parameter"]
                .program
                .automatic_local_names
                .contains("count")
        );
    }

    #[test]
    fn compiles_variable_copies_and_numeric_chirps() {
        let source = "[☕ = 0]\n[start]→[web copy = original]→[chirp(00042)]→[end]";
        assert_eq!(
            compile(source).unwrap(),
            [
                Instruction::Assign(
                    "copy".into(),
                    Expression::Value(Value::Variable("original".into())),
                    true,
                    false
                ),
                Instruction::ChirpValue(Expression::Value(Value::Integer("42".into())))
            ]
        );
    }

    #[test]
    fn compiles_connected_horizontal_wires() {
        let source = include_str!("../tests/fixtures/horizontal_wires.dso");
        assert_eq!(compile(source).unwrap().len(), 4);
    }

    #[test]
    fn compiles_vertical_wires_between_boxes() {
        let source = include_str!("../tests/fixtures/vertical_wires.dso");
        assert_eq!(compile(source).unwrap().len(), 4);
    }

    #[test]
    fn compiles_vertical_paths_at_different_box_columns() {
        let source = include_str!("../tests/fixtures/vertical_offsets.dso");
        assert_eq!(compile(source).unwrap().len(), 4);
        assert_eq!(
            text_outputs("[☕ = 0]\n[start]\n ↓\n[chirp(\"x\")]\n↓\n[end]"),
            ["x"]
        );
        assert_eq!(
            text_outputs("[☕ = 0]\n[start]\n      ↓\n[chirp(\"線\")]\n       ↓\n    [end]"),
            ["線"]
        );
    }

    #[test]
    fn compiles_horizontal_and_vertical_segments() {
        let source = include_str!("../tests/fixtures/mixed_path.dso");
        assert_eq!(compile(source).unwrap().len(), 4);
    }

    #[test]
    fn compares_large_decimal_values_and_conditions() {
        use super::{evaluate_condition, parse_condition};
        let mut variables = std::collections::HashMap::new();
        variables.insert(
            "n".into(),
            super::RuntimeValue::Integer("10000000000000000000000000000000000".into()),
        );
        for (condition, expected) in [
            ("true", true),
            ("false", false),
            ("1 < 2", true),
            ("2 <= 2", true),
            ("3 > 2", true),
            ("3 >= 3", true),
            ("2 == 2", true),
            ("1 != 2", true),
            ("2 < 1", false),
            ("n > 9999999999999999999999999999999999", true),
            ("n == n", true),
        ] {
            assert_eq!(
                evaluate_condition(&parse_condition(condition, false).unwrap(), &variables)
                    .unwrap(),
                expected,
                "{condition}"
            );
        }
        for condition in ["1", "1 < 2 < 3", "true and false", "1 + 1 == 2", "1 ! 2"] {
            assert!(parse_condition(condition, false).is_err(), "{condition}");
        }
        assert!(
            evaluate_condition(&parse_condition("missing > 0", false).unwrap(), &variables)
                .is_err()
        );
    }

    #[test]
    fn evaluates_experimental_logical_conditions_with_short_circuiting() {
        use super::{evaluate_condition, parse_condition};
        let variables = std::collections::HashMap::new();
        for (condition, expected) in [
            ("(1 < 2) && (2 < 3)", true),
            ("0 + 1 < 2 + 1 <= 3", true),
            ("2 < 1 < missing", false),
            ("(false) || (1 < 2)", true),
            ("(false) || (true) && (false)", false),
            ("((false) || (true)) && (true)", true),
            ("(true) || (missing > 0)", true),
            ("(false) && (missing > 0)", false),
            ("!true", false),
            ("! false", true),
            ("!(1 < 2)", false),
            ("!((false) || (false))", true),
            ("(!true) || (true)", true),
            ("(!false) && (true)", true),
        ] {
            let parsed = parse_condition(condition, true)
                .unwrap_or_else(|error| panic!("{condition}: {error:?}"));
            assert_eq!(
                evaluate_condition(&parsed, &variables).unwrap(),
                expected,
                "{condition}"
            );
        }
        assert!(
            evaluate_condition(
                &parse_condition("(false) || (missing > 0)", true).unwrap(),
                &variables
            )
            .is_err()
        );
        for condition in [
            "true && false",
            "(true) && false",
            "(true) &&",
            "((true) && (false)",
            "!!true",
            "!(1)",
            "!(1 < 2",
        ] {
            assert!(parse_condition(condition, true).is_err(), "{condition}");
        }
        assert!(parse_condition("(true) && (false)", false).is_err());
        assert!(parse_condition("!true", false).is_err());

        let chain = (0..1_001)
            .map(|_| "(true)")
            .collect::<Vec<_>>()
            .join(" && ");
        assert!(evaluate_condition(&parse_condition(&chain, true).unwrap(), &variables).unwrap());
    }

    #[test]
    fn experimental_comparison_assignments_preserve_boolean_values() {
        let body = "[start]→[score = 42]→[chirp((score))]→[matched = score >= 40]→[copy = matched]→\
[chirp(copy)]→[same = matched == true]→[chirp(same)]→\
[different = matched == 1]→[chirp(different)]→[if(copy)]─[true]→\
[chirp(\"yes\")]→[end]";
        let column = body[..body.find("[if(").unwrap()].chars().count();
        let source = format!(
            "[☕ = 0]\n{body}\n{indent}│\n{indent}[false]\n{indent}↓\n{indent}[chirp(\"no\")]→[end]",
            indent = " ".repeat(column)
        );
        let program = super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"42\ntrue\ntrue\nfalse\nyes\n");

        let source = source.replace("score = 42", "score = 0");
        let program = super::compile_with_options(&source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false),
            Ok(0)
        );
        assert_eq!(output, b"0\nfalse\nfalse\nfalse\nno\n");

        assert!(super::compile_with_warnings(&source, &mut Vec::new()).is_err());

        for (invalid_source, expected_message) in [
            (
                "[☕ = 0]\n[start]→[flag = true]→[total = flag + 1]→[end]",
                "numeric expression requires integer values",
            ),
            (
                "[☕ = 0]\n[start]→[chirp(true < false)]→[end]",
                "ordering comparisons require values of the same type",
            ),
        ] {
            let program =
                super::compile_with_options(invalid_source, &mut Vec::new(), None, true).unwrap();
            let error = super::execute_with_camera(
                &program,
                &mut Vec::new(),
                None,
                Path::new("<source>"),
                false,
            )
            .unwrap_err();
            assert_ne!(error.0, 0);
            assert!(
                error.1.contains(expected_message),
                "expected {expected_message:?}, got: {}",
                error.1
            );
        }

        let failed_assignment = "[☕ = 0]\n[start]→[matched = true]→[matched = missing == 1]→[end]";
        let program =
            super::compile_with_options(failed_assignment, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        let mut observations = Vec::new();
        let mut input = std::io::Cursor::new(Vec::<u8>::new());
        let mut camera = super::SpiderCam {
            output: &mut observations,
            input: &mut input,
            step: false,
            step_count: 0,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        assert!(
            super::execute_with_camera(
                &program,
                &mut output,
                Some(&mut camera),
                Path::new("<source>"),
                false,
            )
            .unwrap_err()
            .1
            .contains("undefined variable: missing")
        );
        assert!(
            String::from_utf8(observations)
                .unwrap()
                .contains(r#"variables: {[raw] "matched"=[raw] "true"}"#)
        );
    }

    #[test]
    fn typo_suggestions_use_only_initialized_variables() {
        let prefix = "[☕ = 0]\n[start]→[web count = 0]→";
        for expression in [
            "chirp(coutn)",
            "web total = coutn",
            "total = 1 + coutn",
            "total = coutn + 1",
        ] {
            let source = format!("{prefix}[{expression}]→[end]");
            let program = super::compile(&source).unwrap();
            let error = super::execute(&program, &mut Vec::new()).unwrap_err();
            assert!(
                error.1.contains("Did you mean: count?"),
                "{expression}: {error:?}"
            );
        }
        for kind in ["if", "while"] {
            for condition in ["coutn < 3", "1 < coutn"] {
                let source = format!(
                    "{prefix}[{kind} ({condition})]─[true]→[end]\n                        │\n                        [false]\n                        ↓\n                        [end]"
                );
                let program = super::compile(&source).unwrap();
                let error = super::execute(&program, &mut Vec::new()).unwrap_err();
                assert!(
                    error.1.contains("Did you mean: count?"),
                    "{kind} {condition}: {error:?}"
                );
                assert!(!error.1.contains("caffeine exhausted"));
            }
        }
        for source in [
            "[☕ = 0]\n[start]→[chirp(coutn)]→[web count = 0]→[end]",
            "[☕ = 0]\n[start]→[chirp(coutn)]→[end]\n[web count = 0]→[end]",
            "[☕ = 0]\n[start]→[web banana = 0]→[chirp(coutn)]→[end]",
            "[☕ = 0]\n[start]→[web count = count + 1]→[end]",
        ] {
            let error =
                super::execute(&super::compile(source).unwrap(), &mut Vec::new()).unwrap_err();
            assert!(!error.1.contains("Did you mean:"), "{source}: {error:?}");
        }
    }

    #[test]
    fn validates_if_exits_in_multiple_directions() {
        let prefix = "[end]←[chirp(1)]←[true]─";
        let padding = " ".repeat(prefix.chars().count());
        let left = format!(
            "[☕ = 0]\n{prefix}[if (true)]←[start]\n{padding}│\n{padding}[false]\n{padding}↓\n{padding}[end]"
        );
        let up = "[☕ = 0]\n        [end]\n        ↑\n        [true]\n        │\n\
                  [start]→[if (true)]\n        │\n        [false]\n        ↓\n        [end]";
        for source in [&left, up] {
            assert!(super::compile(source).is_ok(), "{source}");
        }
        let cycle = "[☕ = 0]\n[start]→[end]\n┌────────────────┐\n↓                │\n\
                     [if (false)]─[true]┘\n│\n[false]\n↓\n[end]";
        assert!(super::compile(cycle).is_err());
    }

    #[test]
    fn cafe_caffeine_boundaries_and_remaining_supply() {
        let source = include_str!("../../compat-tests/materials/cafe.dso");
        for (orders, cups, expected, remaining) in [
            (3, 3, "300\n600\n900\n目標達成！閉店します\n", 0),
            (2, 3, "300\n600\n目標未達。おつかれさま！\n", 1),
            (0, 0, "目標未達。おつかれさま！\n", 0),
        ] {
            let source = source
                .replace("[☕ = 3]", &format!("[☕ = {cups}]"))
                .replace("count < 3", &format!("count < {orders}"));
            let program = super::compile(&source).unwrap();
            let mut output = Vec::new();
            assert_eq!(super::execute(&program, &mut output).unwrap(), remaining);
            assert_eq!(output, expected.as_bytes());
        }
        let program = super::compile(&source.replace("[☕ = 3]", "[☕ = 2]")).unwrap();
        let mut output = Vec::new();
        let (code, message) = super::execute(&program, &mut output).unwrap_err();
        assert_eq!(code, 1);
        assert!(message.contains("caffeine exhausted"));
        assert_eq!(output, b"300\n600\n");
    }

    #[test]
    fn unpaid_cycle_is_rejected_before_execution() {
        let source = include_str!("../tests/fixtures/loop_unpaid_cycle.dso");
        assert!(
            super::compile(source)
                .err()
                .unwrap()
                .contains("non-caffeine-consuming cycle")
        );
    }

    #[test]
    fn nested_loops_share_caffeine() {
        let prefix = "[start]→[while (true)]─[true]→";
        let row = format!("{prefix}[while (true)]─[true]→[chirp(1)]┘");
        let inner = prefix.chars().count();
        let corner = row.chars().count() - 1;
        let source = format!(
            "[☕ = 2]\n{}┌{}┐\n{}↓{}│\n{row}\n        │{}│\n        [false]{}[false]\n        ↓{}↓\n        [end]{}[end]",
            " ".repeat(inner),
            "─".repeat(corner - inner - 1),
            " ".repeat(inner),
            " ".repeat(corner - inner - 1),
            " ".repeat(inner - 9),
            " ".repeat(inner - 15),
            " ".repeat(inner - 9),
            " ".repeat(inner - 13),
        );
        let program = super::compile(&source).unwrap();
        let mut output = Vec::new();
        let (code, message) = super::execute(&program, &mut output).unwrap_err();
        assert_eq!(code, 1);
        assert!(message.contains("caffeine exhausted"));
        assert_eq!(output, b"1\n");
    }

    #[test]
    fn repeated_stdout_flush_failure_stops_loop_before_update_and_exit() {
        struct RepeatingOutput {
            bytes: Vec<u8>,
            flushes: usize,
        }
        impl std::io::Write for RepeatingOutput {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }

            fn flush(&mut self) -> std::io::Result<()> {
                self.flushes += 1;
                if self.flushes == 3 {
                    Err(std::io::Error::other("third repeated output flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        let source = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../compat-tests/materials/loop.dso"),
        )
        .unwrap();
        let program = super::compile(&source).unwrap();
        let mut output = RepeatingOutput {
            bytes: Vec::new(),
            flushes: 0,
        };
        let mut observation = Vec::new();
        let mut input = std::io::Cursor::new(Vec::<u8>::new());
        let mut camera = super::SpiderCam {
            output: &mut observation,
            input: &mut input,
            step: false,
            step_count: 0,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("source.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(error.1.contains("third repeated output flush failed"));
        assert_eq!(output.bytes, b"0\n1\n2\n");
        assert_eq!(output.flushes, 3);
        let transcript = String::from_utf8_lossy(&observation);
        let headers: Vec<_> = transcript
            .lines()
            .filter(|line| line.starts_with("[SpiderCam step="))
            .collect();
        assert_eq!(headers.len(), 10, "{transcript}");
        assert_eq!(
            headers[9],
            "[SpiderCam step=10 before line=5 offset=52 caffeine=7]"
        );
        let final_frame = transcript.rsplit("[SpiderCam step=").next().unwrap();
        assert!(final_frame.contains("variables: {[raw] \"count\"=[raw] \"2\"}"));
        assert!(final_frame.contains(">>[chirp(count)]<<"));
        assert!(!transcript.contains("[raw] \"count\"=[raw] \"3\""));
        assert!(!transcript.contains("finished"));
    }

    #[test]
    fn final_loop_output_write_failure_keeps_count_two_without_exit() {
        struct FailFinalOutput {
            bytes: Vec<u8>,
        }
        impl std::io::Write for FailFinalOutput {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                if input.starts_with(b"2") {
                    return Err(std::io::Error::other("final loop output write failed"));
                }
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }

            fn flush(&mut self) -> std::io::Result<()> {
                Ok(())
            }
        }

        let source = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../compat-tests/materials/loop.dso"),
        )
        .unwrap();
        let program = super::compile(&source).unwrap();
        let mut output = FailFinalOutput { bytes: Vec::new() };
        let mut observation = Vec::new();
        let mut input = std::io::Cursor::new(Vec::<u8>::new());
        let mut camera = super::SpiderCam {
            output: &mut observation,
            input: &mut input,
            step: false,
            step_count: 0,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("source.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(error.1.contains("final loop output write failed"));
        assert_eq!(output.bytes, b"0\n1\n");
        let transcript = String::from_utf8_lossy(&observation);
        let headers: Vec<_> = transcript
            .lines()
            .filter(|line| line.starts_with("[SpiderCam step="))
            .collect();
        assert_eq!(headers.len(), 10, "{transcript}");
        assert_eq!(
            headers[9],
            "[SpiderCam step=10 before line=5 offset=52 caffeine=7]"
        );
        let final_frame = transcript.rsplit("[SpiderCam step=").next().unwrap();
        assert!(final_frame.contains("variables: {[raw] \"count\"=[raw] \"2\"}"));
        assert!(final_frame.contains(">>[chirp(count)]<<"));
        assert!(!transcript.contains("[raw] \"count\"=[raw] \"3\""));
        assert!(!transcript.contains("finished"));
    }

    #[test]
    fn output_errors_include_source_and_warn_about_partial_output() {
        struct FailingOutput {
            bytes: Vec<u8>,
            limit: usize,
            fail_flush: bool,
        }
        impl std::io::Write for FailingOutput {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                let count = input.len().min(self.limit.saturating_sub(self.bytes.len()));
                if count == 0 {
                    return Err(std::io::Error::other("write failed"));
                }
                self.bytes.extend_from_slice(&input[..count]);
                Ok(count)
            }
            fn flush(&mut self) -> std::io::Result<()> {
                if self.fail_flush {
                    Err(std::io::Error::other("flush failed"))
                } else {
                    Ok(())
                }
            }
        }
        for (box_body, partial) in [("chirp(\"hello\")", "he"), ("chirp(12345)", "12")] {
            let source = format!("[☕ = 0]\n[start]→[{box_body}]→[chirp(\"later\")]→[end]");
            let program = super::compile(&source).unwrap();
            for fail_flush in [false, true] {
                let mut output = FailingOutput {
                    bytes: Vec::new(),
                    limit: if fail_flush { usize::MAX } else { 2 },
                    fail_flush,
                };
                let error = super::execute_with_camera(
                    &program,
                    &mut output,
                    None,
                    std::path::Path::new("source.dso"),
                    false,
                )
                .unwrap_err();
                let cause = if fail_flush {
                    "flush failed"
                } else {
                    "write failed"
                };
                assert_eq!(
                    error,
                    (
                        1,
                        format!(
                            "[raw] \"source.dso\": output failed; some output may already have been written: [raw] \"{cause}\""
                        )
                    )
                );
                let expected = if fail_flush {
                    if box_body == "chirp(12345)" {
                        "12345\n"
                    } else {
                        "hello\n"
                    }
                } else {
                    partial
                };
                assert_eq!(output.bytes, expected.as_bytes());
            }
        }
    }

    #[test]
    fn spidercam_reports_observation_and_input_failures() {
        struct Broken;
        impl std::io::Write for Broken {
            fn write(&mut self, _: &[u8]) -> std::io::Result<usize> {
                Err(std::io::Error::other("broken observation"))
            }
            fn flush(&mut self) -> std::io::Result<()> {
                Ok(())
            }
        }
        let program = super::compile("[☕ = 0]\n[start]→[chirp(1)]→[end]").unwrap();
        let mut output = Vec::new();
        let mut input = std::io::Cursor::new(Vec::<u8>::new());
        let mut broken = Broken;
        let mut camera = super::SpiderCam {
            output: &mut broken,
            input: &mut input,
            step: false,
            step_count: 0,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("test.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert_eq!(
            error.1,
            "[raw] \"test.dso\": [raw] \"SpiderCam output failed; some observation may already have been written: broken observation\""
        );
        assert!(output.is_empty());

        let mut observations = Vec::new();
        let mut bad_input = std::io::BufReader::new(std::io::Cursor::new(vec![0xff, b'\n']));
        let mut camera = super::SpiderCam {
            output: &mut observations,
            input: &mut bad_input,
            step: true,
            step_count: 0,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("test.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(
            error
                .1
                .starts_with("[raw] \"test.dso\": [raw] \"SpiderCam control I/O failed:")
        );
        assert!(output.is_empty());
    }

    #[test]
    fn spidercam_step_unknown_notice_flush_failure_stops_loop() {
        struct FailingNotice {
            bytes: Vec<u8>,
            flushes: usize,
        }
        impl std::io::Write for FailingNotice {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }

            fn flush(&mut self) -> std::io::Result<()> {
                self.flushes += 1;
                if self.flushes == 3 {
                    Err(std::io::Error::other("unknown command notice flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        let program = super::compile("[☕ = 0]\n[start]→[chirp(1)]→[end]").unwrap();
        let mut output = Vec::new();
        let mut notice = FailingNotice {
            bytes: Vec::new(),
            flushes: 0,
        };
        let mut input = std::io::Cursor::new(b"invalid\n\n".to_vec());
        let mut camera = super::SpiderCam {
            output: &mut notice,
            input: &mut input,
            step: true,
            step_count: 0,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("source.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(error.1.contains("SpiderCam control I/O failed"));
        assert!(error.1.contains("unknown command notice flush failed"));
        assert_eq!(input.position(), 8);
        assert!(output.is_empty());
    }

    #[test]
    fn spidercam_step_prompt_flush_failure_does_not_read_or_execute() {
        struct FailingPrompt {
            bytes: Vec<u8>,
            flushes: usize,
        }
        impl std::io::Write for FailingPrompt {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }

            fn flush(&mut self) -> std::io::Result<()> {
                self.flushes += 1;
                if self.flushes == 2 {
                    Err(std::io::Error::other("prompt flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        let program = super::compile("[☕ = 0]\n[start]→[chirp(1)]→[end]").unwrap();
        let mut output = Vec::new();
        let mut prompt = FailingPrompt {
            bytes: Vec::new(),
            flushes: 0,
        };
        let mut input = std::io::Cursor::new(b"\n".to_vec());
        let mut camera = super::SpiderCam {
            output: &mut prompt,
            input: &mut input,
            step: true,
            step_count: 0,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("source.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(error.1.contains("SpiderCam control I/O failed"));
        assert!(error.1.contains("prompt flush failed"));
        assert_eq!(input.position(), 0);
        assert!(output.is_empty());
        assert!(String::from_utf8_lossy(&prompt.bytes).contains("[SpiderCam] Enter:"));
    }

    #[test]
    fn spidercam_reports_partial_observation_and_flush_failures() {
        struct FailingObservation {
            bytes: Vec<u8>,
            fail_flush: bool,
            flushes: usize,
            failed: bool,
        }
        impl std::io::Write for FailingObservation {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                if !self.fail_flush && self.flushes == 2 && !self.failed {
                    self.failed = true;
                    self.bytes.extend_from_slice(&input[..input.len().min(5)]);
                    return Err(std::io::Error::other("write failed"));
                }
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }
            fn flush(&mut self) -> std::io::Result<()> {
                if self.fail_flush && self.flushes == 2 && !self.failed {
                    self.failed = true;
                    Err(std::io::Error::other("flush failed"))
                } else {
                    self.flushes += 1;
                    Ok(())
                }
            }
        }
        let program =
            super::compile("[☕ = 0]\n[start]→[chirp(\"before\")]→[chirp(\"after\")]→[end]")
                .unwrap();
        for fail_flush in [false, true] {
            let mut output = Vec::new();
            let mut observation = FailingObservation {
                bytes: Vec::new(),
                fail_flush,
                flushes: 0,
                failed: false,
            };
            let mut input = std::io::Cursor::new(Vec::<u8>::new());
            let mut camera = super::SpiderCam {
                output: &mut observation,
                input: &mut input,
                step: false,
                step_count: 0,
                display_mode_notice_pending: false,
                safe_display_notice_pending: false,
                safe_source_lines: program
                    .source_lines
                    .iter()
                    .map(|line| super::safe_display(line))
                    .collect(),
            };
            let error = super::execute_with_camera(
                &program,
                &mut output,
                Some(&mut camera),
                std::path::Path::new("source.dso"),
                false,
            )
            .unwrap_err();
            let cause = if fail_flush {
                "flush failed"
            } else {
                "write failed"
            };
            assert_eq!(
                error,
                (
                    1,
                    format!(
                        "[raw] \"source.dso\": [raw] \"SpiderCam output failed; some observation may already have been written: {cause}\""
                    )
                )
            );
            assert!(observation.bytes.starts_with(b"[Spid"));
            assert_eq!(output, b"before\n");
            let transcript = String::from_utf8_lossy(&observation.bytes);
            assert!(transcript.contains(">>[chirp(\\\"before\\\")]<<"));
            assert!(!transcript.contains(">>[end]<<"));
            assert_eq!(observation.flushes, 2);
        }
    }

    #[test]
    fn rounds_addition_half_even_and_handles_large_values() {
        let base = format!("1{}", "0".repeat(34));
        let odd = format!("1{}10", "0".repeat(32));
        let even = format!("1{}20", "0".repeat(32));
        let next = format!("1{}30", "0".repeat(32));
        assert_eq!(add_decimal(&base, "4"), base);
        assert_eq!(add_decimal(&base, "5"), base);
        assert_eq!(add_decimal(&base, "6"), odd);
        assert_eq!(add_decimal(&odd, "5"), even);
        assert_eq!(add_decimal(&even, "5"), even);
        assert_eq!(add_decimal(&even, "6"), next);
        assert_eq!(add_decimal(&"9".repeat(34), "1"), base);
        assert_eq!(
            add_decimal(&format!("1{}", "0".repeat(80)), "1"),
            format!("1{}", "0".repeat(80))
        );
    }

    #[test]
    fn compares_large_integer_variables_by_exact_decimal_value() {
        use super::{Comparison, Condition, Value, evaluate_condition};
        use std::collections::HashMap;

        let lower = format!("1{}", "0".repeat(4_300));
        let higher = format!("1{}1", "0".repeat(4_299));
        let variables = HashMap::from([
            (
                "lower".to_string(),
                super::RuntimeValue::Integer(lower.clone()),
            ),
            ("higher".to_string(), super::RuntimeValue::Integer(higher)),
            ("equal".to_string(), super::RuntimeValue::Integer(lower)),
        ]);
        let condition = |left: &str, operator, right: &str| {
            Condition::Compare(
                vec![
                    Expression::Value(Value::Variable(left.into())),
                    Expression::Value(Value::Variable(right.into())),
                ],
                vec![operator],
            )
        };
        for (operator, expected) in [
            (Comparison::Less, true),
            (Comparison::LessEqual, true),
            (Comparison::Greater, false),
            (Comparison::GreaterEqual, false),
            (Comparison::Equal, false),
            (Comparison::NotEqual, true),
        ] {
            assert_eq!(
                evaluate_condition(&condition("lower", operator, "higher"), &variables).unwrap(),
                expected
            );
        }
        for (operator, expected) in [
            (Comparison::Less, false),
            (Comparison::LessEqual, true),
            (Comparison::Greater, false),
            (Comparison::GreaterEqual, true),
            (Comparison::Equal, true),
            (Comparison::NotEqual, false),
        ] {
            assert_eq!(
                evaluate_condition(&condition("lower", operator, "equal"), &variables).unwrap(),
                expected
            );
        }
    }

    #[test]
    fn rejects_invalid_and_unsupported_sources() {
        for source in [
            "[☕ = 10001]\n[start]→[chirp(\"x\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]→[end]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\q\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{} \")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{D800}\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{110000}\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{0000000}\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{12G}\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{12\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"ok\")]→[chirp(\"\\q\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"ok\")][chirp(\"bad\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"ok\")]→[end]→[chirp(\"extra\")]",
            "[☕ = 3]\n[start]→[web 1name = 1]→[end]",
            "[☕ = 3]\n[start]→[web n = 12345678901234567890123456789012345]→[end]",
            "[☕ = 3]\n[start]→[web n = 1 + 1 + 1]→[end]",
            "[☕ = 3]\n[start]→[web n = 1 + ]→[end]",
            "[☕ = 3]\n[start]→[chirp(12345678901234567890123456789012345)]→[end]",
            "[☕ = 3]\n[start]→[n = -1]→[end]",
            "[☕ = 3]\n[start]→[n = 1name]→[end]",
            "[☕ = 3]\n[start] ─→[chirp(1)]→[end]",
            "[☕ = 3]\n[start]─ →[chirp(1)]→[end]",
            "[☕ = 3]\n[start]─ ─→[chirp(1)]→[end]",
            "[☕ = 3]\n[start]→─[chirp(1)]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"🕷\")]─→[end]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]→[end]\n[extra]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]→[end]\r",
            "[☕ = 3]\n[start]\n↓\n [chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n// comment\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n↑\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]→[end]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]→[chirp(\"y\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n↓\n[chirp(\"y\")]\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n↓\n[chirp(\"\\q\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n↓\n ↓\n[chirp(\"y\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n│\n\n↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n│\n// gap\n↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n │\n↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n│\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n│\n↓\n[chirp(\"x\")]\n│\n[end]",
            "[☕ = 3]\n[start]\n│\n ↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n       ↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n     ↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"線\")]\n         ↓\n      [end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"ok\")]\n↓\n[end]\n[chirp(\"extra\")]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]\n          ↓\n[chirp(1)]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"線\")]\n                 ↓\n                 [chirp(1)]─→[end]",
        ] {
            assert!(compile(source).is_err(), "unexpected acceptance: {source}");
        }
    }
}
