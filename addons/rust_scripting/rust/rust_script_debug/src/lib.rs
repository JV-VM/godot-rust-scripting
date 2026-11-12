use proc_macro::TokenStream;
use quote::quote;
use syn::spanned::Spanned;
use syn::visit_mut::{self, VisitMut};

/// Inserts source-line checkpoints into compiled Rust script methods.
#[proc_macro_attribute]
pub fn debug_script(_attribute: TokenStream, item: TokenStream) -> TokenStream {
    let mut implementation = syn::parse_macro_input!(item as syn::ItemImpl);
    let trait_impl = implementation.trait_.is_some();
    for member in &mut implementation.items {
        if let syn::ImplItem::Fn(method) = member {
            let callback = matches!(method.sig.ident.to_string().as_str(),
                "ready" | "process" | "physics_process" | "call_method" | "enter_tree" | "exit_tree" | "input" | "unhandled_input" | "unhandled_key_input" | "gui_input" | "notification" | "draw" | "get_minimum_size" | "has_point" | "integrate_forces_2d" | "integrate_forces_3d" | "get_configuration_warnings" | "setup_local_to_scene" | "input_event_2d" | "input_event_3d");
            if method.sig.receiver().is_some() && (!trait_impl || callback) {
                Instrument.visit_block_mut(&mut method.block);
            }
        }
    }
    quote!(#implementation).into()
}

struct Instrument;

impl VisitMut for Instrument {
    // Nested futures/closures have independent lifetimes and captures. Injecting
    // `self` would change move semantics and prevent valid static futures.
    fn visit_expr_async_mut(&mut self, _expr: &mut syn::ExprAsync) {}
    fn visit_expr_closure_mut(&mut self, _expr: &mut syn::ExprClosure) {}
    fn visit_item_fn_mut(&mut self, _item: &mut syn::ItemFn) {}

    fn visit_block_mut(&mut self, block: &mut syn::Block) {
        let old = std::mem::take(&mut block.stmts);
        for mut statement in old {
            visit_mut::visit_stmt_mut(self, &mut statement);
            let line = statement.span().start().line as i32;
            if line > 0 {
                block.stmts.push(syn::parse_quote! {
                    #[cfg(debug_assertions)]
                    // Automatic instrumentation must not borrow self: local field borrows
                    // can span multiple statements or nested control flow.
                    crate::debug::checkpoint(#line);
                });
            }
            block.stmts.push(statement);
        }
    }
}
