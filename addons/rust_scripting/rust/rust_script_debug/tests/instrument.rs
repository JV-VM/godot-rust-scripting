use std::cell::RefCell;

use rust_script_debug::debug_script;

thread_local! { static VISITED: RefCell<Vec<i32>> = const { RefCell::new(Vec::new()) }; }

mod debug {
    pub fn checkpoint(line: i32) {
        super::VISITED.with(|visited| visited.borrow_mut().push(line));
    }
}

struct Script;



#[debug_script]
impl Script {
    fn run(&mut self, branch: bool) -> i32 {
        let value = 3;
        if branch {
            return value + 1;
        }
        value
    }
}

#[test]
fn visits_executed_statements_at_original_lines() {
    assert_eq!(Script.run(true), 4);
    let visited = VISITED.with(|visited| visited.replace(Vec::new()));
    assert!(visited.contains(&20));
    assert!(visited.contains(&22));
    assert!(!visited.contains(&24));
}

struct Borrowed { value: Option<i32> }
#[debug_script]
impl Borrowed {
    fn update(&mut self) -> i32 {
        if let Some(value) = self.value.as_mut() {
            *value += 1;
            *value += 2;
        }
        let value = &mut self.value;
        let output = value.as_mut().unwrap();
        *output += 3;
        *output
    }
}
#[test]
fn instrumentation_preserves_mutable_field_borrows() {
    let mut value=Borrowed {value:Some(1)};
    assert_eq!(value.update(),7);
}
