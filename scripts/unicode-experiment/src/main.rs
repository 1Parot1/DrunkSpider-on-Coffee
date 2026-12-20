use icu_segmenter::GraphemeClusterSegmenter;
use std::io::{self, BufRead, Write};

fn code_point_boundaries(text: &str, neo: bool) -> Result<Vec<usize>, String> {
    let segmenter = if neo {
        GraphemeClusterSegmenter::new_neo()
    } else {
        GraphemeClusterSegmenter::new()
    };
    let mut offsets = text
        .char_indices()
        .map(|(byte, _)| byte)
        .collect::<Vec<_>>();
    offsets.push(text.len());
    segmenter
        .segment_str(text)
        .map(|byte| {
            offsets
                .binary_search(&byte)
                .map_err(|_| format!("boundary {byte} is not a code point boundary"))
        })
        .collect()
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if args.len() == 1 && args[0] == "--version" {
        println!("icu_segmenter 2.4.0 engine=default");
        return Ok(());
    }
    if args.len() == 2 && args[0] == "--version" && args[1] == "--neo" {
        println!("icu_segmenter 2.4.0 engine=neo");
        return Ok(());
    }
    let neo = if args.is_empty() {
        false
    } else if args.len() == 1 && args[0] == "--neo" {
        true
    } else {
        return Err("unsupported arguments".into());
    };
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut output = stdout.lock();
    for line in stdin.lock().lines() {
        let line = line?;
        let text: String = line
            .split_ascii_whitespace()
            .map(|code| {
                u32::from_str_radix(code, 16)
                    .ok()
                    .and_then(char::from_u32)
                    .ok_or_else(|| format!("invalid Unicode scalar: {code}"))
            })
            .collect::<Result<_, _>>()?;
        let boundaries = code_point_boundaries(&text, neo)?
            .into_iter()
            .map(|position| position.to_string())
            .collect::<Vec<_>>();
        writeln!(output, "{}", boundaries.join(","))?;
    }

    output.flush()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::code_point_boundaries;

    #[test]
    fn converts_byte_boundaries_to_code_point_offsets() {
        for neo in [false, true] {
            assert_eq!(code_point_boundaries("A🕷️B", neo).unwrap(), [0, 1, 3, 4]);
            assert_eq!(code_point_boundaries("\r\n", neo).unwrap(), [0, 2]);
            assert_eq!(code_point_boundaries("", neo).unwrap(), [0]);
        }
    }

    #[test]
    fn engines_are_distinct_for_linker_followed_by_consonant() {
        let text = "\u{094d}\u{0915}";
        assert_eq!(code_point_boundaries(text, false).unwrap(), [0, 1, 2]);
        assert_eq!(code_point_boundaries(text, true).unwrap(), [0, 2]);
    }
}
