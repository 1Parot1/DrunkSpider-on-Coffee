use icu_segmenter::GraphemeClusterSegmenter;
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::error::Error;
use std::fs;
use std::io::{self, BufRead, Write};
use std::path::Path;

type Range = (u32, u32, String);
pub(super) type Result<T> = std::result::Result<T, Box<dyn Error>>;

#[derive(Debug)]
pub(super) struct ClusterWidthError {
    pub(super) cluster: Option<String>,
    pub(super) reason: String,
}

impl ClusterWidthError {
    pub(super) fn new(cluster: &str, reason: impl Into<String>) -> Self {
        Self {
            cluster: Some(cluster.to_owned()),
            reason: reason.into(),
        }
    }
}

impl From<&str> for ClusterWidthError {
    fn from(reason: &str) -> Self {
        Self {
            cluster: None,
            reason: reason.to_owned(),
        }
    }
}

impl From<String> for ClusterWidthError {
    fn from(reason: String) -> Self {
        Self {
            cluster: None,
            reason,
        }
    }
}

impl std::fmt::Display for ClusterWidthError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str(&self.reason)
    }
}

impl Error for ClusterWidthError {}

fn read_data(dir: &Path, name: &str, expected: &str) -> Result<String> {
    let path = dir.join(name);
    let bytes = fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    let digest = format!("{:x}", Sha256::digest(&bytes));
    if digest != expected {
        return Err(format!("{}: unexpected SHA-256 {digest}", path.display()).into());
    }
    Ok(String::from_utf8(bytes)?)
}

fn range(text: &str) -> Result<(u32, u32)> {
    let mut parts = text.split("..");
    let start = u32::from_str_radix(parts.next().ok_or("missing range")?, 16)?;
    let end = match parts.next() {
        Some(end) => u32::from_str_radix(end, 16)?,
        None => start,
    };
    if parts.next().is_some() || start > end || end > 0x10ffff {
        return Err(format!("invalid range {text:?}").into());
    }
    Ok((start, end))
}

fn properties(text: &str) -> Result<Vec<Range>> {
    let mut records = Vec::new();
    for line in text.lines() {
        let content = line.split('#').next().unwrap_or("").trim();
        if content.is_empty() {
            continue;
        }
        let fields: Vec<_> = content.split(';').map(str::trim).collect();
        if fields.len() != 2 || fields[1].is_empty() {
            return Err(format!("invalid property record: {line}").into());
        }
        let (start, end) = range(fields[0])?;
        records.push((start, end, fields[1].into()));
    }
    if records.is_empty() {
        return Err("empty property data".into());
    }
    Ok(records)
}

fn property<'a>(records: &'a [Range], code: u32) -> Result<Option<&'a str>> {
    let mut matches = records
        .iter()
        .filter(|(start, end, _)| *start <= code && code <= *end);
    let found = matches.next().map(|(_, _, value)| value.as_str());
    if matches.next().is_some() {
        return Err(format!("overlapping properties at U+{code:04X}").into());
    }
    Ok(found)
}

fn contains(records: &[Range], code: u32, wanted: &str) -> Result<bool> {
    let count = records
        .iter()
        .filter(|(start, end, name)| *start <= code && code <= *end && name == wanted)
        .count();
    if count > 1 {
        return Err(format!("duplicate {wanted} at U+{code:04X}").into());
    }
    Ok(count == 1)
}

fn variations(text: &str) -> Result<HashSet<(u32, u32)>> {
    let mut result = HashSet::new();
    for line in text.lines() {
        let content = line.split('#').next().unwrap_or("").trim();
        if content.is_empty() {
            continue;
        }
        let fields: Vec<_> = content.split(';').map(str::trim).collect();
        if fields.len() != 3 || !fields[2].is_empty() {
            return Err(format!("invalid variation record: {line}").into());
        }
        let selector = match fields[1] {
            "text style" => 0xfe0e,
            "emoji style" => 0xfe0f,
            _ => return Err(format!("invalid variation style: {line}").into()),
        };
        let parts: Vec<_> = fields[0].split_whitespace().collect();
        if parts.len() != 2 {
            return Err(format!("invalid variation sequence: {line}").into());
        }
        let base = u32::from_str_radix(parts[0], 16)?;
        let vs = u32::from_str_radix(parts[1], 16)?;
        if base > 0x10ffff || vs != selector || !result.insert((base, vs)) {
            return Err(format!("invalid or duplicate variation sequence: {line}").into());
        }
    }
    if result.is_empty() {
        return Err("empty variation data".into());
    }
    Ok(result)
}

fn basic_emoji(text: &str) -> Result<Vec<Range>> {
    let mut records = Vec::new();
    for line in text.lines() {
        let content = line.split('#').next().unwrap_or("").trim();
        if content.is_empty() {
            continue;
        }
        let fields: Vec<_> = content.split(';').map(str::trim).collect();
        if fields.len() != 3 || fields.iter().any(|field| field.is_empty()) {
            return Err(format!("invalid emoji sequence record: {line}").into());
        }
        if fields[1] == "Basic_Emoji" && fields[0].split_whitespace().count() == 1 {
            let (start, end) = range(fields[0])?;
            records.push((start, end, "Basic_Emoji".into()));
        }
    }
    if records.is_empty() {
        return Err("no Basic_Emoji singleton data".into());
    }
    Ok(records)
}

fn rgi_flags(text: &str) -> Result<HashSet<(u32, u32)>> {
    let mut result = HashSet::new();
    for line in text.lines() {
        let content = line.split('#').next().unwrap_or("").trim();
        if content.is_empty() {
            continue;
        }
        let fields: Vec<_> = content.split(';').map(str::trim).collect();
        if fields.len() != 3 || fields.iter().any(|field| field.is_empty()) {
            return Err(format!("invalid emoji sequence record: {line}").into());
        }
        if fields[1] != "RGI_Emoji_Flag_Sequence" {
            continue;
        }
        let parts: Vec<_> = fields[0].split_whitespace().collect();
        if parts.len() != 2
            || parts
                .iter()
                .any(|part| !part.bytes().all(|b| b.is_ascii_hexdigit()))
        {
            return Err(format!("invalid RGI flag sequence: {line}").into());
        }
        let first = u32::from_str_radix(parts[0], 16)?;
        let second = u32::from_str_radix(parts[1], 16)?;
        if !(0x1f1e6..=0x1f1ff).contains(&first)
            || !(0x1f1e6..=0x1f1ff).contains(&second)
            || !result.insert((first, second))
        {
            return Err(format!("invalid or duplicate RGI flag sequence: {line}").into());
        }
    }
    if result.is_empty() {
        return Err("no RGI flag sequence data".into());
    }
    Ok(result)
}

fn rgi_tags(text: &str) -> Result<HashSet<Vec<u32>>> {
    let mut result = HashSet::new();
    for line in text.lines() {
        let content = line.split('#').next().unwrap_or("").trim();
        if content.is_empty() {
            continue;
        }
        let fields: Vec<_> = content.split(';').map(str::trim).collect();
        if fields.len() != 3 || fields.iter().any(|field| field.is_empty()) {
            return Err(format!("invalid emoji sequence record: {line}").into());
        }
        if fields[1] != "RGI_Emoji_Tag_Sequence" {
            continue;
        }
        let points: Vec<u32> = fields[0]
            .split_whitespace()
            .map(|code| {
                if !code.bytes().all(|b| b.is_ascii_hexdigit()) {
                    return Err(format!("invalid code point: {code}"));
                }
                u32::from_str_radix(code, 16).map_err(|e| format!("invalid code point: {e}"))
            })
            .collect::<std::result::Result<_, _>>()?;
        if points.len() < 3
            || points[0] != 0x1f3f4
            || points.last() != Some(&0xe007f)
            || points[1..points.len() - 1]
                .iter()
                .any(|code| !matches!(code, 0xe0030..=0xe0039 | 0xe0061..=0xe007a))
            || !result.insert(points)
        {
            return Err(format!("invalid or duplicate RGI tag sequence: {line}").into());
        }
    }
    if result.is_empty() {
        return Err("no RGI tag sequence data".into());
    }
    Ok(result)
}

fn rgi_modifiers(text: &str, emoji: &[Range]) -> Result<HashSet<(u32, u32)>> {
    let mut result = HashSet::new();
    for line in text.lines() {
        let content = line.split('#').next().unwrap_or("").trim();
        if content.is_empty() {
            continue;
        }
        let fields: Vec<_> = content.split(';').map(str::trim).collect();
        if fields.len() != 3 || fields.iter().any(|field| field.is_empty()) {
            return Err(format!("invalid emoji sequence record: {line}").into());
        }
        if fields[1] != "RGI_Emoji_Modifier_Sequence" {
            continue;
        }
        let parts: Vec<_> = fields[0].split_whitespace().collect();
        if parts.len() != 2
            || parts
                .iter()
                .any(|part| !part.bytes().all(|b| b.is_ascii_hexdigit()))
        {
            return Err(format!("invalid modifier sequence: {line}").into());
        }
        let base = u32::from_str_radix(parts[0], 16)?;
        let modifier = u32::from_str_radix(parts[1], 16)?;
        if char::from_u32(base).is_none()
            || !contains(emoji, base, "Emoji_Modifier_Base")?
            || !contains(emoji, modifier, "Emoji_Modifier")?
            || !result.insert((base, modifier))
        {
            return Err(format!("invalid or duplicate modifier sequence: {line}").into());
        }
    }
    if result.is_empty() {
        return Err("no RGI modifier sequence data".into());
    }
    Ok(result)
}

fn emoji_keycaps(text: &str) -> Result<HashSet<(u32, u32, u32)>> {
    let mut result = HashSet::new();
    for line in text.lines() {
        let content = line.split('#').next().unwrap_or("").trim();
        if content.is_empty() {
            continue;
        }
        let fields: Vec<_> = content.split(';').map(str::trim).collect();
        if fields.len() != 3 || fields.iter().any(|field| field.is_empty()) {
            return Err(format!("invalid emoji sequence record: {line}").into());
        }
        if fields[1] != "Emoji_Keycap_Sequence" {
            continue;
        }
        let parts: Vec<_> = fields[0].split_whitespace().collect();
        if parts.len() != 3
            || parts
                .iter()
                .any(|part| !part.bytes().all(|b| b.is_ascii_hexdigit()))
        {
            return Err(format!("invalid keycap sequence: {line}").into());
        }
        let sequence = (
            u32::from_str_radix(parts[0], 16)?,
            u32::from_str_radix(parts[1], 16)?,
            u32::from_str_radix(parts[2], 16)?,
        );
        if !matches!(sequence.0, 0x23 | 0x2a | 0x30..=0x39)
            || sequence.1 != 0xfe0f
            || sequence.2 != 0x20e3
            || !result.insert(sequence)
        {
            return Err(format!("invalid or duplicate keycap sequence: {line}").into());
        }
    }
    if result.is_empty() {
        return Err("no emoji keycap sequence data".into());
    }
    Ok(result)
}

fn rgi_zwj_sequences(text: &str) -> Result<HashSet<Vec<u32>>> {
    let mut result = HashSet::new();
    for line in text.lines() {
        let content = line.split('#').next().unwrap_or("").trim();
        if content.is_empty() {
            continue;
        }
        let fields: Vec<_> = content.split(';').map(str::trim).collect();
        if fields.len() != 3 || fields[1] != "RGI_Emoji_ZWJ_Sequence" || fields[2].is_empty() {
            return Err(format!("invalid emoji ZWJ record: {line}").into());
        }
        let points: Vec<u32> = fields[0]
            .split_whitespace()
            .map(|code| {
                if !code.bytes().all(|b| b.is_ascii_hexdigit()) {
                    return Err(format!("invalid code point: {code}"));
                }
                u32::from_str_radix(code, 16).map_err(|e| format!("invalid code point: {e}"))
            })
            .collect::<std::result::Result<_, _>>()?;
        if points.len() < 3
            || !points.contains(&0x200d)
            || points.iter().any(|&code| char::from_u32(code).is_none())
            || !result.insert(points)
        {
            return Err(format!("invalid or duplicate emoji ZWJ sequence: {line}").into());
        }
    }
    if result.is_empty() {
        return Err("empty emoji ZWJ sequence data".into());
    }
    Ok(result)
}

fn verify_indic(text: &str) -> Result<()> {
    let mut found = [false; 39];
    for line in text.lines() {
        let content = line.split('#').next().unwrap_or("").trim();
        let fields: Vec<_> = content.split(';').map(str::trim).collect();
        if fields.len() != 3 || fields[1] != "InCB" {
            continue;
        }
        let (start, end) = range(fields[0])?;
        for (index, seen) in found.iter_mut().enumerate() {
            let (code, expected) = match index {
                37 => (0x094d, "Linker"),
                38 => (0x200d, "Extend"),
                _ => (0x0915 + index as u32, "Consonant"),
            };
            if start <= code && code <= end {
                if *seen || fields[2] != expected {
                    return Err(format!("invalid InCB property for U+{code:04X}").into());
                }
                *seen = true;
            }
        }
    }
    if found.iter().any(|seen| !seen) {
        return Err("missing required InCB property".into());
    }
    Ok(())
}

fn indic_conjunct(points: &[u32]) -> bool {
    let Some((&first, mut rest)) = points.split_first() else {
        return false;
    };
    if !(0x0915..=0x0939).contains(&first) {
        return false;
    }
    let mut joins = 0;
    while !rest.is_empty() {
        if rest[0] != 0x094d {
            return false;
        }
        rest = &rest[1..];
        if rest.first() == Some(&0x200d) {
            rest = &rest[1..];
        }
        match rest.split_first() {
            Some((&code, remaining)) if (0x0915..=0x0939).contains(&code) => {
                rest = remaining;
                joins += 1;
            }
            _ => return false,
        }
    }
    joins > 0
}

fn indic_nukta_conjunct(points: &[u32]) -> bool {
    matches!(
        points,
        [first, 0x093c, 0x094d, last]
            if (0x0915..=0x0939).contains(first) && (0x0915..=0x0939).contains(last)
    )
}

const NUKTA_CONSONANT_DECOMPOSITIONS: [(u32, u32); 8] = [
    (0x0958, 0x0915),
    (0x0959, 0x0916),
    (0x095a, 0x0917),
    (0x095b, 0x091c),
    (0x095c, 0x0921),
    (0x095d, 0x0922),
    (0x095e, 0x092b),
    (0x095f, 0x092f),
];

fn nukta_consonant_end(points: &[u32], index: usize) -> Option<usize> {
    let code = *points.get(index)?;
    if NUKTA_CONSONANT_DECOMPOSITIONS
        .iter()
        .any(|(precomposed, _)| *precomposed == code)
    {
        return Some(index + 1);
    }
    if NUKTA_CONSONANT_DECOMPOSITIONS
        .iter()
        .any(|(_, consonant)| *consonant == code)
        && points.get(index + 1) == Some(&0x093c)
    {
        return Some(index + 2);
    }
    None
}

fn indic_precomposed_nukta_conjunct(points: &[u32]) -> bool {
    matches!(
        points,
        [first, 0x094d, last]
            if NUKTA_CONSONANT_DECOMPOSITIONS
                .iter()
                .any(|(precomposed, _)| *precomposed == *first)
                && (0x0915..=0x0939).contains(last)
    )
}

fn indic_canonical_nukta_conjunct(points: &[u32]) -> bool {
    let Some(left_end) = nukta_consonant_end(points, 0) else {
        return false;
    };
    if points.get(left_end) != Some(&0x094d) {
        return false;
    }
    nukta_consonant_end(points, left_end + 1) == Some(points.len())
}

fn indic_trailing_nukta_conjunct(points: &[u32]) -> bool {
    if points.len() < 3 || !(0x0915..=0x0939).contains(&points[0]) || points[1] != 0x094d {
        return false;
    }
    nukta_consonant_end(points, 2) == Some(points.len())
}

pub(super) struct WidthData {
    categories: Vec<Range>,
    east_asian: Vec<Range>,
    properties: Vec<Range>,
    emoji: Vec<Range>,
    variations: HashSet<(u32, u32)>,
    basic_emoji: Vec<Range>,
    flags: HashSet<(u32, u32)>,
    keycaps: HashSet<(u32, u32, u32)>,
    modifiers: HashSet<(u32, u32)>,
    tags: HashSet<Vec<u32>>,
    rgi_zwj: HashSet<Vec<u32>>,
}

#[derive(Debug, PartialEq, Eq)]
pub(super) enum Width {
    Cells(u8),
    Unknown(String),
    Unsupported,
}

impl WidthData {
    pub(super) fn load(dir: &Path) -> Result<Self> {
        let read = |name, hash| read_data(dir, name, hash);
        let indic = read(
            "DerivedCoreProperties-18.0.0.txt",
            "09c928886a178fcafd93c29e4bd59073a058e5a100b716d425cb563ab50f68c9",
        )?;
        verify_indic(&indic)?;
        let categories = read(
            "DerivedGeneralCategory-18.0.0.txt",
            "d6b151d2d40ee9b1876d26f417980f45ffae47b6055ccf7203cb31f07a030f94",
        )?;
        let east = read(
            "EastAsianWidth-18.0.0.txt",
            "a0cf29eacd00cfcaec4381c6b7c281685f18dbb4e7ff82b4076ccb342ca839aa",
        )?;
        if !east
            .lines()
            .any(|line| line == "# @missing: 0000..10FFFF; N")
        {
            return Err("unexpected East Asian Width default".into());
        }
        let props = read(
            "PropList-18.0.0.txt",
            "f438f532e8737bb8a2702126cdf9c4af5e357c58c7acf9d9eb2fc7c1a1d955d6",
        )?;
        let emoji = read(
            "emoji-data-18.0.0.txt",
            "80d00f8e616a0ef27fd6b8de3b758c06383b5d917e2977709578e68baf733bf1",
        )?;
        let variation = read(
            "emoji-variation-sequences-18.0.0.txt",
            "ff1707564aa1f1b2fcf4ec92d609d4cb26940bc0d4dcf07f5328ad6879e84da3",
        )?;
        let sequences = read(
            "emoji-sequences-18.0.0.txt",
            "1823dce71f3dd9cb0ad1976797baee4ffbdc1909756f43af8ce4c57f732843a4",
        )?;
        let zwj_sequences = read(
            "emoji-zwj-sequences-18.0.0.txt",
            "f61b5213bdf85a57741a9f903cb38d0f39a3d13be6ff4aca3b39857e859a9191",
        )?;
        let emoji = properties(&emoji)?;
        let modifiers = rgi_modifiers(&sequences, &emoji)?;
        Ok(Self {
            categories: properties(&categories)?,
            east_asian: properties(&east)?,
            properties: properties(&props)?,
            emoji,
            variations: variations(&variation)?,
            basic_emoji: basic_emoji(&sequences)?,
            flags: rgi_flags(&sequences)?,
            keycaps: emoji_keycaps(&sequences)?,
            modifiers,
            tags: rgi_tags(&sequences)?,
            rgi_zwj: rgi_zwj_sequences(&zwj_sequences)?,
        })
    }

    fn category(&self, code: u32) -> Result<&str> {
        property(&self.categories, code)?
            .ok_or_else(|| format!("missing category at U+{code:04X}").into())
    }

    pub(super) fn width(&self, text: &str) -> Result<Width> {
        let boundaries: Vec<_> = GraphemeClusterSegmenter::new_neo()
            .segment_str(text)
            .collect();
        if text.is_empty() || boundaries != [0, text.len()] {
            return Ok(Width::Unsupported);
        }
        let points: Vec<u32> = text.chars().map(u32::from).collect();
        if self.rgi_zwj.contains(&points) || self.tags.contains(&points) {
            return Ok(Width::Cells(2));
        }
        if let [first, second, third] = points.as_slice() {
            if self.keycaps.contains(&(*first, *second, *third)) {
                return Ok(Width::Cells(2));
            }
        }
        if let [first, second] = points.as_slice() {
            if self.modifiers.contains(&(*first, *second)) {
                return Ok(Width::Cells(2));
            }
        }
        if indic_conjunct(&points) {
            return Ok(Width::Cells(2));
        }
        if indic_nukta_conjunct(&points) {
            return Ok(Width::Cells(2));
        }
        if indic_precomposed_nukta_conjunct(&points) || indic_canonical_nukta_conjunct(&points) {
            return Ok(Width::Cells(2));
        }
        if indic_trailing_nukta_conjunct(&points) {
            return Ok(Width::Cells(2));
        }
        if points.len() == 3
            && (0x0915..=0x0939).contains(&points[0])
            && points[1..] == [0x094d, 0x200c]
        {
            return Ok(Width::Cells(1));
        }
        let mut category_reasons = Vec::new();
        let mut unassigned_codes = HashSet::new();
        for &code in &points {
            if contains(&self.properties, code, "Noncharacter_Code_Point")? {
                category_reasons.push(format!("noncharacter U+{code:04X}"));
                continue;
            }
            match self.category(code)? {
                "Cn" => {
                    category_reasons.push(format!("unassigned code point U+{code:04X}"));
                    unassigned_codes.insert(code);
                }
                "Co" => {
                    category_reasons.push(format!("private-use code point U+{code:04X}"));
                }
                _ => {}
            }
        }
        if !category_reasons.is_empty() {
            let mut reasons = category_reasons;
            for pair in points.windows(2) {
                let [base, selector] = pair else {
                    unreachable!();
                };
                if unassigned_codes.contains(base)
                    && matches!(selector, 0xfe0e | 0xfe0f)
                    && !self.variations.contains(&(*base, *selector))
                {
                    reasons.push(format!("undefined variation U+{base:04X} U+{selector:04X}"));
                }
            }
            return Ok(Width::Unknown(reasons.join("; ")));
        }
        let mut end = points.len();
        while end > 0 {
            let code = points[end - 1];
            if contains(&self.properties, code, "Variation_Selector")?
                || !matches!(self.category(code)?, "Mn" | "Mc" | "Me")
            {
                break;
            }
            end -= 1;
            let prefix = &points[..end];
            if self.rgi_zwj.contains(prefix)
                || self.tags.contains(prefix)
                || matches!(prefix, [first, second] if self.modifiers.contains(&(*first, *second)))
            {
                return Ok(Width::Cells(2));
            }
        }
        let base = points[0];
        if (0x1f1e6..=0x1f1ff).contains(&base) {
            let pair = points
                .get(1)
                .is_some_and(|code| (0x1f1e6..=0x1f1ff).contains(code));
            let suffix = &points[if pair { 2 } else { 1 }..];
            if let [selector @ (0xfe0e | 0xfe0f)] = suffix {
                let last_indicator = if pair { points[1] } else { base };
                return Ok(if self.variations.contains(&(last_indicator, *selector)) {
                    Width::Unsupported
                } else if pair && !self.flags.contains(&(base, points[1])) {
                    Width::Unknown(format!(
                        "non-RGI flag; undefined variation U+{last_indicator:04X} U+{selector:04X}"
                    ))
                } else if !pair {
                    Width::Unknown(format!(
                        "single regional indicator; undefined variation U+{last_indicator:04X} U+{selector:04X}"
                    ))
                } else {
                    Width::Unknown(format!(
                        "undefined variation U+{last_indicator:04X} U+{:04X}",
                        selector
                    ))
                });
            }
            for &code in suffix {
                if contains(&self.properties, code, "Variation_Selector")?
                    || !matches!(self.category(code)?, "Mn" | "Mc" | "Me")
                {
                    return Ok(Width::Unsupported);
                }
            }
            return Ok(if pair && self.flags.contains(&(base, points[1])) {
                Width::Cells(2)
            } else {
                Width::Unknown(if pair {
                    "non-RGI flag".into()
                } else {
                    "single regional indicator".into()
                })
            });
        }
        let category = self.category(base)?;
        if !matches!(category.chars().next(), Some('L' | 'N' | 'P' | 'S' | 'Z'))
            || contains(&self.emoji, base, "Emoji_Modifier")?
        {
            return Ok(Width::Unsupported);
        }
        let mut selector = None;
        for (index, &code) in points.iter().enumerate().skip(1) {
            if matches!(code, 0xfe0e | 0xfe0f) {
                if index != 1 || selector.is_some() {
                    return Ok(Width::Unsupported);
                }
                if !self.variations.contains(&(base, code)) {
                    return Ok(Width::Unknown(format!(
                        "undefined variation U+{base:04X} U+{code:04X}"
                    )));
                }
                selector = Some(code);
            } else if contains(&self.properties, code, "Variation_Selector")?
                || contains(&self.emoji, code, "Emoji_Modifier")?
                || !matches!(self.category(code)?, "Mn" | "Mc" | "Me")
            {
                return Ok(Width::Unsupported);
            }
        }
        if selector == Some(0xfe0f)
            || (selector != Some(0xfe0e) && contains(&self.basic_emoji, base, "Basic_Emoji")?)
        {
            return Ok(Width::Cells(2));
        }
        match property(&self.east_asian, base)?.unwrap_or("N") {
            "W" | "F" => Ok(Width::Cells(2)),
            "N" | "Na" | "H" | "A" => Ok(Width::Cells(1)),
            value => Err(format!("unexpected East Asian Width: {value}").into()),
        }
    }

    #[allow(dead_code)]
    pub(super) fn display_segments(
        &self,
        text: &str,
    ) -> std::result::Result<Vec<(usize, usize, u8)>, ClusterWidthError> {
        let boundaries: Vec<_> = GraphemeClusterSegmenter::new_neo()
            .segment_str(text)
            .collect();
        if text.is_empty() {
            return Ok(Vec::new());
        }
        let mut segments = Vec::with_capacity(boundaries.len().saturating_sub(1));
        for pair in boundaries.windows(2) {
            let start = pair[0];
            let end = pair[1];
            let cluster = &text[start..end];
            let width = match self
                .width(cluster)
                .map_err(|error| ClusterWidthError::new(cluster, error.to_string()))?
            {
                Width::Cells(width) => width,
                Width::Unknown(reason) => return Err(ClusterWidthError::new(cluster, reason)),
                Width::Unsupported => {
                    return Err(ClusterWidthError::new(cluster, "unsupported cluster"));
                }
            };
            segments.push((start, end, width));
        }
        Ok(segments)
    }

    #[allow(dead_code)]
    pub(super) fn display_width(&self, text: &str) -> Result<usize> {
        self.display_segments(text)?
            .into_iter()
            .try_fold(0usize, |total, (_, _, width)| {
                total
                    .checked_add(width as usize)
                    .ok_or_else(|| "display width overflow".into())
            })
    }
}

#[allow(dead_code)]
pub(super) fn main() -> Result<()> {
    let mut args = std::env::args_os().skip(1);
    let dir = args
        .next()
        .ok_or("usage: width-subset-experiment DATA_DIRECTORY")?;
    if args.next().is_some() {
        return Err("usage: width-subset-experiment DATA_DIRECTORY".into());
    }
    let data = WidthData::load(Path::new(&dir))?;
    let mut stdout = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        let text: String = line?
            .split_ascii_whitespace()
            .map(|point| {
                u32::from_str_radix(point, 16)
                    .ok()
                    .and_then(char::from_u32)
                    .ok_or_else(|| format!("invalid Unicode scalar: {point}"))
            })
            .collect::<std::result::Result<_, _>>()?;
        let result = match data.width(&text)? {
            Width::Cells(1) => "1",
            Width::Cells(2) => "2",
            Width::Unknown(_) => "unknown",
            Width::Unsupported => "unsupported",
            Width::Cells(other) => return Err(format!("unexpected width: {other}").into()),
        };
        writeln!(stdout, "{result}")?;
    }
    stdout.flush()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unknown_width_reasons_distinguish_codepoint_categories() {
        let data = WidthData {
            categories: vec![
                (0x0308, 0x0308, "Mn".into()),
                (0x0378, 0x0378, "Cn".into()),
                (0xe000, 0xe000, "Co".into()),
                (0xfdd0, 0xfdd0, "Cn".into()),
                (0xfe0e, 0xfe0e, "Mn".into()),
                (0xfe0f, 0xfe0f, "Mn".into()),
            ],
            east_asian: vec![],
            properties: vec![
                (0xfdd0, 0xfdd0, "Noncharacter_Code_Point".into()),
                (0xfe0e, 0xfe0e, "Variation_Selector".into()),
                (0xfe0f, 0xfe0f, "Variation_Selector".into()),
            ],
            emoji: vec![],
            variations: HashSet::new(),
            basic_emoji: vec![],
            flags: HashSet::new(),
            keycaps: HashSet::new(),
            modifiers: HashSet::new(),
            tags: HashSet::new(),
            rgi_zwj: HashSet::new(),
        };
        for (text, expected) in [
            ("\u{378}", "unassigned code point U+0378"),
            ("\u{e000}", "private-use code point U+E000"),
            ("\u{fdd0}", "noncharacter U+FDD0"),
        ] {
            assert_eq!(data.width(text).unwrap(), Width::Unknown(expected.into()));
        }
        let cluster_error = data.display_segments("\u{378}\u{308}").unwrap_err();
        assert_eq!(cluster_error.cluster.as_deref(), Some("\u{378}\u{308}"));
        assert_eq!(cluster_error.reason, "unassigned code point U+0378");
        assert_eq!(
            data.display_width("\u{fdd0}").unwrap_err().to_string(),
            "noncharacter U+FDD0"
        );
        assert_eq!(
            data.display_width("\u{378}\u{fe0f}")
                .unwrap_err()
                .to_string(),
            "unassigned code point U+0378; undefined variation U+0378 U+FE0F"
        );
        assert_eq!(
            data.display_width("\u{378}\u{fe0e}")
                .unwrap_err()
                .to_string(),
            "unassigned code point U+0378; undefined variation U+0378 U+FE0E"
        );
        assert_eq!(
            data.display_width("\u{fdd0}\u{fe0f}")
                .unwrap_err()
                .to_string(),
            "noncharacter U+FDD0"
        );
        assert_eq!(
            data.display_width("\u{fdd0}\u{fe0e}")
                .unwrap_err()
                .to_string(),
            "noncharacter U+FDD0"
        );
        for selector in ['\u{fe0e}', '\u{fe0f}'] {
            assert_eq!(
                data.display_width(&format!("\u{e000}{selector}"))
                    .unwrap_err()
                    .to_string(),
                "private-use code point U+E000"
            );
        }
    }

    #[test]
    fn defined_regional_indicator_variation_remains_unsupported() {
        let data = WidthData {
            categories: vec![
                (0x1f1e6, 0x1f1ff, "So".into()),
                (0xfe0f, 0xfe0f, "Mn".into()),
            ],
            east_asian: vec![],
            properties: vec![],
            emoji: vec![],
            variations: HashSet::from([(0x1f1f5, 0xfe0f)]),
            basic_emoji: vec![],
            flags: HashSet::from([(0x1f1ef, 0x1f1f5)]),
            keycaps: HashSet::new(),
            modifiers: HashSet::new(),
            tags: HashSet::new(),
            rgi_zwj: HashSet::new(),
        };
        assert_eq!(data.width("🇯🇵\u{fe0f}").unwrap(), Width::Unsupported);
        let cluster_error = data.display_segments("🇯🇵\u{fe0f}").unwrap_err();
        assert_eq!(cluster_error.cluster.as_deref(), Some("🇯🇵\u{fe0f}"));
        assert_eq!(cluster_error.reason, "unsupported cluster");
    }

    #[test]
    fn display_segments_wraps_unexpected_width_data_with_cluster() {
        let data = WidthData {
            categories: vec![(0x0041, 0x0041, "Lu".into()), (0x6f22, 0x6f22, "Lo".into())],
            east_asian: vec![
                (0x0041, 0x0041, "invalid".into()),
                (0x6f22, 0x6f22, "W".into()),
            ],
            properties: vec![],
            emoji: vec![],
            variations: HashSet::new(),
            basic_emoji: vec![],
            flags: HashSet::new(),
            keycaps: HashSet::new(),
            modifiers: HashSet::new(),
            tags: HashSet::new(),
            rgi_zwj: HashSet::new(),
        };
        assert_eq!(data.width("漢").unwrap(), Width::Cells(2));
        let error = data.display_segments("漢A").unwrap_err();
        assert_eq!(error.cluster.as_deref(), Some("A"));
        assert_eq!(error.reason, "unexpected East Asian Width: invalid");
    }

    #[test]
    fn regional_indicator_variation_reasons_are_ordered() {
        let data = regional_indicator_test_data();
        assert_eq!(
            data.width("🇦\u{fe0f}").unwrap(),
            Width::Unknown("single regional indicator; undefined variation U+1F1E6 U+FE0F".into())
        );
        assert_eq!(
            data.width("🇦🇦\u{fe0f}").unwrap(),
            Width::Unknown("non-RGI flag; undefined variation U+1F1E6 U+FE0F".into())
        );
        assert_eq!(
            data.width("🇯🇵\u{fe0f}").unwrap(),
            Width::Unknown("undefined variation U+1F1F5 U+FE0F".into())
        );
    }

    #[test]
    fn regional_indicator_mark_and_variation_mixes_are_unsupported() {
        let data = regional_indicator_test_data();
        for indicator in ["🇦", "🇦🇦", "🇯🇵"] {
            for mark in ["\u{0308}", "\u{093e}", "\u{20dd}"] {
                for selector in ["\u{fe0e}", "\u{fe0f}"] {
                    for text in [
                        format!("{indicator}{mark}{selector}"),
                        format!("{indicator}{selector}{mark}"),
                    ] {
                        assert_eq!(data.width(&text).unwrap(), Width::Unsupported, "{text}");
                    }
                }
            }
        }
    }

    fn regional_indicator_test_data() -> WidthData {
        WidthData {
            categories: vec![
                (0x0308, 0x0308, "Mn".into()),
                (0x093e, 0x093e, "Mc".into()),
                (0x20dd, 0x20dd, "Me".into()),
                (0xfe0e, 0xfe0e, "Mn".into()),
                (0xfe0f, 0xfe0f, "Mn".into()),
                (0x1f1e6, 0x1f1ff, "So".into()),
            ],
            east_asian: vec![],
            properties: vec![
                (0xfe0e, 0xfe0e, "Variation_Selector".into()),
                (0xfe0f, 0xfe0f, "Variation_Selector".into()),
            ],
            emoji: vec![],
            variations: HashSet::new(),
            basic_emoji: vec![],
            flags: HashSet::from([(0x1f1ef, 0x1f1f5)]),
            keycaps: HashSet::new(),
            modifiers: HashSet::new(),
            tags: HashSet::new(),
            rgi_zwj: HashSet::new(),
        }
    }

    #[test]
    fn malformed_records_are_rejected() {
        assert!(range("005A..0041").is_err());
        assert!(range("110000").is_err());
        assert!(properties("0041 ; Na ; bad").is_err());
        assert!(property(&properties("0041 ; Na\n0041 ; W").unwrap(), 0x41).is_err());
        assert!(variations("00A9 FE0F ; text style;").is_err());
        assert!(basic_emoji("2615..2614 ; Basic_Emoji ; x").is_err());
        let flag = "1F1EF 1F1F5 ; RGI_Emoji_Flag_Sequence ; Japan\n";
        assert_eq!(rgi_flags(flag).unwrap().len(), 1);
        assert!(rgi_flags(&format!("{flag}{flag}")).is_err());
        assert!(rgi_flags("1F1EF D800 ; RGI_Emoji_Flag_Sequence ; x").is_err());
        assert!(rgi_flags("1F1EF ; RGI_Emoji_Flag_Sequence ; x").is_err());
        assert!(rgi_flags("").is_err());
        let keycap = "0031 FE0F 20E3 ; Emoji_Keycap_Sequence ; one\n";
        assert_eq!(emoji_keycaps(keycap).unwrap().len(), 1);
        assert!(emoji_keycaps(&format!("{keycap}{keycap}")).is_err());
        assert!(emoji_keycaps("0031 FE0E 20E3 ; Emoji_Keycap_Sequence ; x").is_err());
        assert!(emoji_keycaps("0041 FE0F 20E3 ; Emoji_Keycap_Sequence ; x").is_err());
        assert!(emoji_keycaps("0031 FE0F +20E3 ; Emoji_Keycap_Sequence ; x").is_err());
        assert!(emoji_keycaps("").is_err());
        let emoji = vec![
            (0x1f44d, 0x1f44d, "Emoji_Modifier_Base".into()),
            (0x1f3fb, 0x1f3ff, "Emoji_Modifier".into()),
        ];
        let modifier = "1F44D 1F3FD ; RGI_Emoji_Modifier_Sequence ; x\n";
        assert_eq!(rgi_modifiers(modifier, &emoji).unwrap().len(), 1);
        assert!(rgi_modifiers(&format!("{modifier}{modifier}"), &emoji).is_err());
        assert!(rgi_modifiers("D800 1F3FD ; RGI_Emoji_Modifier_Sequence ; x", &emoji).is_err());
        assert!(rgi_modifiers("0041 1F3FD ; RGI_Emoji_Modifier_Sequence ; x", &emoji).is_err());
        assert!(rgi_modifiers("1F44D 1F3FA ; RGI_Emoji_Modifier_Sequence ; x", &emoji).is_err());
        assert!(rgi_modifiers("1F44D +1F3FD ; RGI_Emoji_Modifier_Sequence ; x", &emoji).is_err());
        assert!(rgi_modifiers("", &emoji).is_err());
        let tag = "1F3F4 E0067 E0062 E0065 E006E E0067 E007F ; RGI_Emoji_Tag_Sequence ; England\n";
        assert_eq!(rgi_tags(tag).unwrap().len(), 1);
        assert!(rgi_tags(&format!("{tag}{tag}")).is_err());
        assert!(rgi_tags("1F3F4 E0067 ; RGI_Emoji_Tag_Sequence ; x").is_err());
        assert!(rgi_tags("1F3F4 E007F ; RGI_Emoji_Tag_Sequence ; x").is_err());
        assert!(rgi_tags("1F3F4 D800 E007F ; RGI_Emoji_Tag_Sequence ; x").is_err());
        assert!(rgi_tags("1F3F4 +E0067 E007F ; RGI_Emoji_Tag_Sequence ; x").is_err());
        assert!(rgi_tags("1F3F3 E0067 E007F ; RGI_Emoji_Tag_Sequence ; x").is_err());
        assert!(rgi_tags("").is_err());
        let valid = "1F469 200D 1F4BB ; RGI_Emoji_ZWJ_Sequence ; x\n";
        assert_eq!(rgi_zwj_sequences(valid).unwrap().len(), 1);
        assert!(rgi_zwj_sequences(&format!("{valid}{valid}")).is_err());
        assert!(rgi_zwj_sequences("1F469 200D D800 ; RGI_Emoji_ZWJ_Sequence ; x").is_err());
        assert!(rgi_zwj_sequences("1F469 1F4BB ; RGI_Emoji_ZWJ_Sequence ; x").is_err());
    }

    #[test]
    fn missing_data_is_an_error() {
        assert!(WidthData::load(Path::new("/nonexistent-drunkspider-width-data")).is_err());
    }

    #[test]
    fn indic_properties_must_be_complete_and_unique() {
        let valid = "0915..0939 ; InCB; Consonant\n094D ; InCB; Linker\n200D ; InCB; Extend\n";
        assert!(verify_indic(valid).is_ok());
        assert!(
            verify_indic(
                "0915..0938 ; InCB; Consonant\n094D ; InCB; Linker\n200D ; InCB; Extend\n"
            )
            .is_err()
        );
        assert!(verify_indic(&format!("{valid}0915 ; InCB; Consonant\n")).is_err());
        assert!(
            verify_indic(
                "0915..0939 ; InCB; Consonant\n094D ; InCB; Extend\n200D ; InCB; Extend\n"
            )
            .is_err()
        );
        assert!(verify_indic("0915..0939 ; InCB; Consonant\n094D ; InCB; Linker\n").is_err());
    }

    #[test]
    fn indic_pattern_limits_joiner_to_after_linker() {
        assert!(indic_conjunct(&[0x0915, 0x094d, 0x200d, 0x0924]));
        assert!(indic_conjunct(&[
            0x0915, 0x094d, 0x0924, 0x094d, 0x200d, 0x092f
        ]));
        for bad in [
            &[0x0915][..],
            &[0x0915, 0x200d, 0x094d, 0x0924],
            &[0x0915, 0x094d, 0x200d, 0x200d, 0x0924],
            &[0x0915, 0x094d, 0x200d],
            &[0x0915, 0x094d, 0x200d, 0x0958],
        ] {
            assert!(!indic_conjunct(bad));
        }
    }

    #[test]
    fn indic_nukta_pattern_requires_one_nukta_before_linker() {
        assert!(indic_nukta_conjunct(&[0x0915, 0x093c, 0x094d, 0x0924]));
        assert!(indic_nukta_conjunct(&[0x0939, 0x093c, 0x094d, 0x0915]));
        for bad in [
            &[0x0915, 0x094d, 0x093c, 0x0924][..],
            &[0x0915, 0x093c, 0x094d][..],
            &[0x0914, 0x093c, 0x094d, 0x0924][..],
            &[0x0915, 0x093c, 0x094d, 0x093a][..],
            &[0x0915, 0x093c, 0x093c, 0x094d, 0x0924][..],
        ] {
            assert!(!indic_nukta_conjunct(bad));
        }
    }

    #[test]
    fn indic_precomposed_nukta_pattern_requires_linker_and_consonant() {
        assert!(indic_precomposed_nukta_conjunct(&[0x0958, 0x094d, 0x0924]));
        assert!(indic_precomposed_nukta_conjunct(&[0x095f, 0x094d, 0x0939]));
        assert!(!indic_precomposed_nukta_conjunct(&[0x0915, 0x094d, 0x0924]));
        assert!(!indic_precomposed_nukta_conjunct(&[
            0x0958, 0x093c, 0x094d, 0x0924
        ]));
        assert!(!indic_precomposed_nukta_conjunct(&[0x0958, 0x094d, 0x093a]));
        assert!(!indic_precomposed_nukta_conjunct(&[0x0958, 0x094d]));
    }

    #[test]
    fn indic_canonical_nukta_conjunct_accepts_all_representations() {
        for (precomposed_left, decomposed_left) in NUKTA_CONSONANT_DECOMPOSITIONS {
            for (precomposed_right, decomposed_right) in NUKTA_CONSONANT_DECOMPOSITIONS {
                for left in [vec![precomposed_left], vec![decomposed_left, 0x093c]] {
                    for right in [vec![precomposed_right], vec![decomposed_right, 0x093c]] {
                        let mut points = left.clone();
                        points.push(0x094d);
                        points.extend(right);
                        assert!(indic_canonical_nukta_conjunct(&points));
                    }
                }
            }
        }
        for bad in [
            &[0x0958, 0x0959][..],
            &[0x0958, 0x093c, 0x094d, 0x0924][..],
            &[0x0958, 0x094d, 0x0924][..],
            &[0x0915, 0x093c, 0x094d, 0x0924][..],
            &[0x0958, 0x093c, 0x094d, 0x0959][..],
            &[0x0958, 0x094d, 0x093c, 0x0959][..],
        ] {
            assert!(!indic_canonical_nukta_conjunct(bad));
        }
    }

    #[test]
    fn indic_trailing_nukta_pattern_accepts_precomposed_and_decomposed_forms() {
        assert!(indic_trailing_nukta_conjunct(&[0x0915, 0x094d, 0x0958]));
        assert!(indic_trailing_nukta_conjunct(&[
            0x0915, 0x094d, 0x0915, 0x093c
        ]));
        assert!(indic_trailing_nukta_conjunct(&[0x0939, 0x094d, 0x095f]));
        assert!(indic_trailing_nukta_conjunct(&[
            0x0939, 0x094d, 0x092f, 0x093c
        ]));
        for bad in [
            &[0x0915, 0x0958, 0x094d][..],
            &[0x0915, 0x094d, 0x0958, 0x093c][..],
            &[0x0915, 0x094d, 0x093a][..],
            &[0x0914, 0x094d, 0x0958][..],
        ] {
            assert!(!indic_trailing_nukta_conjunct(bad));
        }
    }
}
