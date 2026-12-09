//! Parse only RustScript source storage in Godot text resources. No script or
//! expression is evaluated. Quoted values may span lines, as Godot's saver does.
pub fn sources(text: &str) -> Result<Vec<(String, String)>, String> {
    let mut result = Vec::new();
    let mut section = None;
    let mut root_rust = false;
    let mut offset = 0;
    while offset < text.len() {
        let end = text[offset..].find('\n').map_or(text.len(), |n| offset + n);
        let line = text[offset..end].trim();
        if line.starts_with('[') {
            if line.starts_with("[gd_resource ") {
                root_rust = line.contains("type=\"RustScript\"");
            }
            section = if (line.starts_with("[sub_resource ") || line.starts_with("[gd_resource "))
                && line.contains("type=\"RustScript\"")
            {
                if line.starts_with("[gd_resource ") {
                    Some(String::new())
                } else {
                    let start = line.find("id=\"").ok_or("RustScript resource ID missing")? + 3;
                    Some(quoted(&line[start..])?.0)
                }
            } else if line == "[resource]" && root_rust {
                Some(String::new())
            } else {
                None
            };
        } else if let Some(id) = section.as_ref() {
            let property = line.split_once('=');
            if let Some((name, _)) = property {
                if matches!(name.trim(), "rust_source_code" | "source_code") {
                    let local = text[offset..end].find('=').unwrap() + 1;
                    let tail = &text[offset + local..];
                    let spaces = tail.len() - tail.trim_start().len();
                    let (source, consumed) = quoted(&tail[spaces..])?;
                    if source
                        .lines()
                        .next()
                        .is_some_and(|l| l.trim() == "// godot-rust-script")
                    {
                        result.push((id.clone(), source));
                    }
                    offset += local + spaces + consumed;
                    // Do not interpret section-like Rust strings as resource headers.
                    continue;
                }
            }
        }
        offset = if end < text.len() { end + 1 } else { end };
    }
    Ok(result)
}

fn quoted(text: &str) -> Result<(String, usize), String> {
    if !text.starts_with('"') {
        return Err("Expected quoted Rust source in Godot resource".into());
    }
    let mut chars = text.char_indices();
    chars.next();
    let mut value = String::new();
    while let Some((index, c)) = chars.next() {
        if c == '"' {
            return Ok((value, index + 1));
        }
        if c != '\\' {
            value.push(c);
            continue;
        }
        let (_, escaped) = chars.next().ok_or("Truncated resource string escape")?;
        value.push(match escaped {
            'n' => '\n',
            'r' => '\r',
            't' => '\t',
            'b' => '\u{8}',
            'f' => '\u{c}',
            'v' => '\u{b}',
            'a' => '\u{7}',
            '\\' => '\\',
            '"' => '"',
            '\'' => '\'',
            'u' | 'U' => {
                let count = if escaped == 'u' { 4 } else { 6 };
                let mut code = 0;
                for _ in 0..count {
                    code = code * 16
                        + chars
                            .next()
                            .and_then(|(_, c)| c.to_digit(16))
                            .ok_or("Invalid Unicode escape")?;
                }
                if (0xd800..=0xdbff).contains(&code) {
                    if chars.next().map(|(_, c)| c) != Some('\\')
                        || chars.next().map(|(_, c)| c) != Some('u')
                    {
                        return Err("Unpaired resource Unicode surrogate".into());
                    }
                    let mut low = 0;
                    for _ in 0..4 {
                        low = low * 16
                            + chars
                                .next()
                                .and_then(|(_, c)| c.to_digit(16))
                                .ok_or("Invalid low surrogate")?;
                    }
                    if !(0xdc00..=0xdfff).contains(&low) {
                        return Err("Invalid low surrogate".into());
                    }
                    code = 0x10000 + ((code - 0xd800) << 10) + (low - 0xdc00);
                }
                char::from_u32(code).ok_or("Invalid resource Unicode scalar")?
            }
            _ => return Err(format!("Unsupported Godot string escape: {escaped}")),
        });
    }
    Err("Unterminated Rust source in Godot resource".into())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn embedded_source_preserves_multiline_quotes_unicode_and_section_text() {
        let code =
            "// godot-rust-script\n// [node name=\"not a resource\"]\nconst NAME:&str=\"😀\";\n";
        let text = format!(
            "[gd_scene format=3]\n[sub_resource type=\"RustScript\" id=\"RustScript_a\"]\nrust_source_code = {}\n[node name=\"Root\"]\n",
            serde_json::to_string(code).unwrap()
        );
        assert_eq!(
            sources(&text).unwrap(),
            vec![("RustScript_a".into(), code.into())]
        );
        let literal = text.replace("\\n", "\n");
        assert_eq!(sources(&literal).unwrap()[0].1, code);
        assert_eq!(quoted("\"\\uD83D\\uDE00\"").unwrap().0, "😀");
    }
    #[test]
    fn only_marked_rust_resources_are_compilation_units() {
        assert!(
            sources(
                "[sub_resource type=\"GDScript\" id=\"x\"]\nsource_code = \"// godot-rust-script\""
            )
            .unwrap()
            .is_empty()
        );
        assert!(
            sources("[gd_resource type=\"RustScript\"]\nrust_source_code = \"pub struct Core;\"")
                .unwrap()
                .is_empty()
        );
        assert!(sources("[gd_resource type=\"RustScript\"]\nrust_source_code = \"broken").is_err());
    }
}
