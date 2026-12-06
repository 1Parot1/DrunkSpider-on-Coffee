use std::collections::HashMap;

pub(super) fn close_matches<'a>(
    missing: &str,
    variables: &'a HashMap<String, String>,
) -> Vec<&'a str> {
    let target = missing.as_bytes();
    let mut positions: [Vec<usize>; 128] = std::array::from_fn(|_| Vec::new());
    for (index, &byte) in target.iter().enumerate() {
        positions[byte as usize].push(index);
    }
    if target.len() >= 200 {
        let popular = target.len() / 100 + 1;
        for indices in &mut positions {
            if indices.len() > popular {
                indices.clear();
            }
        }
    }

    let mut results = Vec::new();
    for name in variables.keys() {
        let candidate = name.as_bytes();
        let total = target.len() + candidate.len();
        let mut counts = [0usize; 128];
        for &byte in target {
            counts[byte as usize] += 1;
        }
        let mut common = 0;
        for &byte in candidate {
            let count = &mut counts[byte as usize];
            if *count > 0 {
                *count -= 1;
                common += 1;
            }
        }
        if 2.0 * common as f64 / (total as f64) < 0.8 {
            continue;
        }
        let matched = matching_length(candidate, target, &positions);
        let ratio = 2.0 * matched as f64 / total as f64;
        if ratio >= 0.8 {
            results.push((ratio, name.as_str()));
        }
    }
    results.sort_unstable_by(|a, b| b.0.total_cmp(&a.0).then_with(|| b.1.cmp(a.1)));
    results.truncate(3);
    results.into_iter().map(|(_, name)| name).collect()
}

fn matching_length(a: &[u8], b: &[u8], positions: &[Vec<usize>; 128]) -> usize {
    let mut ranges = vec![(0, a.len(), 0, b.len())];
    let mut total = 0;
    while let Some((alo, ahi, blo, bhi)) = ranges.pop() {
        let (mut best_i, mut best_j, mut size) = (alo, blo, 0);
        let mut previous = HashMap::new();
        for i in alo..ahi {
            let mut current = HashMap::new();
            for &j in &positions[a[i] as usize] {
                if j < blo {
                    continue;
                }
                if j >= bhi {
                    break;
                }
                let length = previous.get(&j.wrapping_sub(1)).copied().unwrap_or(0) + 1;
                current.insert(j, length);
                if length > size {
                    best_i = i + 1 - length;
                    best_j = j + 1 - length;
                    size = length;
                }
            }
            previous = current;
        }
        while best_i > alo && best_j > blo && a[best_i - 1] == b[best_j - 1] {
            best_i -= 1;
            best_j -= 1;
            size += 1;
        }
        while best_i + size < ahi && best_j + size < bhi && a[best_i + size] == b[best_j + size] {
            size += 1;
        }
        if size > 0 {
            total += size;
            if alo < best_i && blo < best_j {
                ranges.push((alo, best_i, blo, best_j));
            }
            if best_i + size < ahi && best_j + size < bhi {
                ranges.push((best_i + size, ahi, best_j + size, bhi));
            }
        }
    }
    total
}

#[cfg(test)]
mod tests {
    use super::close_matches;
    use std::collections::HashMap;

    fn variables(names: &[&str]) -> HashMap<String, String> {
        names
            .iter()
            .map(|name| ((*name).into(), "0".into()))
            .collect()
    }

    #[test]
    fn ranks_and_limits_candidates() {
        let vars = variables(&["count_a", "count_b", "count_c", "count_d", "banana"]);
        assert_eq!(
            close_matches("count", &vars),
            ["count_d", "count_c", "count_b"]
        );
        assert_eq!(close_matches("coutn", &variables(&["count"])), ["count"]);
        assert_eq!(close_matches("ab", &variables(&["abc"])), ["abc"]);
        assert!(close_matches("a", &variables(&["abc"])).is_empty());
        assert!(close_matches("coutn", &variables(&["banana"])).is_empty());
    }

    #[test]
    fn popular_characters_follow_sequence_matcher_rules() {
        let target = format!("{}x", "a".repeat(199));
        let same_prefix = format!("{}y", "a".repeat(199));
        let different_prefix = format!("b{}", "a".repeat(199));
        assert_eq!(
            close_matches(&target, &variables(&[&same_prefix])),
            [same_prefix]
        );
        assert!(close_matches(&target, &variables(&[&different_prefix])).is_empty());
    }

    #[test]
    fn matching_blocks_and_ties_match_python_ranking() {
        assert_eq!(
            close_matches(
                "abcdefghij",
                &variables(&["abXcdYefghij", "abcdefghix", "abcxefghij", "xxabcdefghij"])
            ),
            ["xxabcdefghij", "abXcdYefghij", "abcxefghij"]
        );
        assert_eq!(
            close_matches("ab", &variables(&["abc", "a_b", "acb"])),
            ["acb", "abc", "a_b"]
        );
        let target = format!("{}x", "a".repeat(199));
        let candidates = variables(&[
            &format!("{}y", "a".repeat(199)),
            &format!("b{}", "a".repeat(199)),
            &format!("{}xy", "a".repeat(198)),
        ]);
        assert_eq!(
            close_matches(&target, &candidates),
            [
                format!("{}xy", "a".repeat(198)),
                format!("{}y", "a".repeat(199))
            ]
        );
        assert_eq!(
            close_matches(
                "xaacbcaaaaabaabacbaa",
                &variables(&["xaacbcaaaabbaabaabaa", "xaacbcaaaaabaaaacaaa"])
            ),
            ["xaacbcaaaabbaabaabaa", "xaacbcaaaaabaaaacaaa"]
        );
        assert_eq!(
            close_matches("abcd", &variables(&["abcdxy", "abcdxyz"])),
            ["abcdxy"]
        );
        for length in [199, 200, 201, 299, 300] {
            let popular = length / 100 + 1;
            let target = format!("{}x", "a".repeat(length - 1));
            let same_prefix = format!("{}y", "a".repeat(length - 1));
            let shifted = format!("b{}x", "a".repeat(length - 2));
            let extended = format!("{}xy", "a".repeat(length - 2));
            let at_popular_threshold = format!(
                "{}{}x",
                "a".repeat(popular),
                "b".repeat(length - popular - 1)
            );
            let above_popular_threshold = format!(
                "{}{}x",
                "a".repeat(popular + 1),
                "b".repeat(length - popular - 2)
            );
            assert_eq!(
                close_matches(
                    &target,
                    &variables(&[
                        &same_prefix,
                        &shifted,
                        &extended,
                        &at_popular_threshold,
                        &above_popular_threshold
                    ])
                ),
                [&shifted, &extended, &same_prefix],
                "length={length}"
            );
        }
    }
}
