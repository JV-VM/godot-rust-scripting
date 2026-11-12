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
            let callback = matches!(
                method.sig.ident.to_string().as_str(),
                "ready"
                    | "process"
                    | "physics_process"
                    | "call_method"
                    | "enter_tree"
                    | "exit_tree"
                    | "input"
                    | "unhandled_input"
                    | "unhandled_key_input"
                    | "gui_input"
                    | "notification"
                    | "draw"
                    | "get_minimum_size"
                    | "has_point"
                    | "integrate_forces_2d"
                    | "integrate_forces_3d"
                    | "get_configuration_warnings"
                    | "setup_local_to_scene"
                    | "input_event_2d"
                    | "input_event_3d"
            );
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

mod authoring;
#[proc_macro_attribute]
pub fn rust_script(attribute: TokenStream, item: TokenStream) -> TokenStream {
    let options = syn::parse_macro_input!(attribute as authoring::Options);
    let implementation = syn::parse_macro_input!(item as syn::ItemImpl);
    authoring::script(options, implementation)
        .unwrap_or_else(syn::Error::into_compile_error)
        .into()
}
#[proc_macro_attribute]
pub fn rust_handlers(_attribute: TokenStream, item: TokenStream) -> TokenStream {
    let implementation = syn::parse_macro_input!(item as syn::ItemImpl);
    authoring::handlers(implementation)
        .unwrap_or_else(syn::Error::into_compile_error)
        .into()
}
#[proc_macro_derive(RustScriptProperties, attributes(export))]
pub fn rust_script_properties(item: TokenStream) -> TokenStream {
    let input = syn::parse_macro_input!(item as syn::DeriveInput);
    authoring::fields(input)
        .unwrap_or_else(syn::Error::into_compile_error)
        .into()
}

#[test]
fn authoring_expansion_is_valid_rust() {
    let input = syn::parse_quote!(impl Example {
     #[constructor] fn initialize(&mut self,#[owner] owner:&mut Gd<Node>,value:i64)->Result<(),GString>{Ok(())}
     #[func] fn clear(&mut self){}
     #[func] fn add(&mut self,value:i64,#[default(2)] amount:i64)->i64{value*amount}
     #[signal] fn changed(value:i64){}
     #[callback] fn ready(&mut self,owner:&mut Gd<Object>){}
    });
    let tokens = authoring::script(syn::parse_quote!(fields, tool), input).unwrap();
    syn::parse2::<syn::File>(tokens.clone()).unwrap_or_else(|e| panic!("{e}: {tokens}"));
}

#[test]
fn authoring_rejects_ambiguous_or_unrepresentable_declarations() {
    for input in [
        quote!(impl Example{#[func]fn f(self){}}),
        quote!(impl Example{#[func]async fn f(&mut self){}}),
        quote!(impl Example{#[func]fn f<T>(&mut self,t:T){}}),
        quote!(impl Example{#[func]fn f(&mut self,#[default(1)] a:i64,b:i64){}}),
        quote!(impl Example{#[signal]fn changed(a:i64){println!("lost");}}),
        quote!(impl Example{#[func(rename="lost")]fn f(&mut self){}}),
        quote!(impl Example{#[func]fn f(&mut self){}#[signal]fn f(){}}),
    ] {
        assert!(authoring::script(syn::parse_quote!(), syn::parse2(input).unwrap()).is_err());
    }
}

#[test]
fn handler_metadata_cannot_target_another_type() {
    assert!(
        authoring::handlers(syn::parse_quote!(impl Other {#[func]fn changed(&self){}})).is_err()
    );
    assert!(
        authoring::handlers(syn::parse_quote!(
            impl<T> Script {
                #[func]
                fn changed(&self) {}
            }
        ))
        .is_err()
    );
}
