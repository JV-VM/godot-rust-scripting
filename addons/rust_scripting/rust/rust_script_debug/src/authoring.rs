//! Typed authoring expansion. No runtime registration, filesystem reads or unsafe casts.
use proc_macro2::TokenStream;
use quote::{quote, quote_spanned};
use syn::{
    parse::{Parse, ParseStream},
    spanned::Spanned,
    *,
};

pub struct Options {
    fields: bool,
    tool: bool,
    handlers: Vec<ImplItem>,
}
impl Parse for Options {
    fn parse(input: ParseStream) -> Result<Self> {
        let mut value = Self {
            fields: false,
            tool: false,
            handlers: vec![],
        };
        while !input.is_empty() {
            let name: Ident = input.parse()?;
            match name.to_string().as_str() {
                "fields" => value.fields = true,
                "tool" => value.tool = true,
                "handlers_source" => {
                    input.parse::<Token![=]>()?;
                    let source: LitStr = input.parse()?;
                    let implementation: ItemImpl =
                        syn::parse_str(&format!("impl Script {{{}}}", source.value()))?;
                    value.handlers.extend(implementation.items);
                }
                "handlers" => {
                    let body;
                    braced!(body in input);
                    while !body.is_empty() {
                        value.handlers.push(body.parse()?);
                    }
                }
                _ => {
                    return Err(Error::new(
                        name.span(),
                        "expected fields, tool, or generated handlers {...}",
                    ));
                }
            }
            if !input.is_empty() {
                input.parse::<Token![,]>()?;
            }
        }
        Ok(value)
    }
}
fn tag(attrs: &[Attribute], name: &str) -> bool {
    attrs.iter().any(|a| a.path().is_ident(name))
}
fn strip(attrs: &mut Vec<Attribute>) {
    attrs.retain(|a| {
        !matches!(
            a.path().get_ident().map(ToString::to_string).as_deref(),
            Some(
                "func"
                    | "signal"
                    | "constructor"
                    | "callback"
                    | "virtual_method"
                    | "constant"
                    | "owner"
                    | "default"
            )
        )
    });
}
fn invalid<T: Spanned>(node: &T, message: &str) -> Error {
    Error::new(node.span(), message)
}
fn return_info(output: &ReturnType) -> TokenStream {
    match output {
        ReturnType::Default => quote!(godot::prelude::VariantType::NIL),
        ReturnType::Type(_, ty) if matches!(ty.as_ref(),Type::Tuple(t) if t.elems.is_empty()) => {
            quote!(godot::prelude::VariantType::NIL)
        }
        ReturnType::Type(_, ty) => {
            quote!(godot::register::info::PropertyInfo::new_var::<#ty>("").variant_type)
        }
    }
}
struct Method {
    method: ImplItemFn,
    kind: String,
    names: Vec<Ident>,
    types: Vec<Type>,
    defaults: Vec<Expr>,
    owner: Option<(Ident, Type)>,
}
fn method(mut m: ImplItemFn) -> Result<Option<Method>> {
    let kinds: Vec<_> = [
        "func",
        "signal",
        "constructor",
        "callback",
        "virtual_method",
    ]
    .into_iter()
    .filter(|k| tag(&m.attrs, k))
    .collect();
    if kinds.is_empty() {
        return Ok(None);
    }
    if kinds.len() != 1 {
        return Err(invalid(
            &m,
            "one authoring attribute per method is required",
        ));
    }
    if m.sig.asyncness.is_some()
        || m.sig.unsafety.is_some()
        || !m.sig.generics.params.is_empty()
        || m.sig.variadic.is_some()
    {
        return Err(invalid(
            &m.sig,
            "exported methods must be safe, synchronous and nongeneric; put async/worker code in helpers",
        ));
    }
    if m.attrs
        .iter()
        .any(|a| a.path().is_ident("cfg") || a.path().is_ident("cfg_attr"))
    {
        return Err(invalid(
            &m,
            "conditional declarations require a stable reflected signature; put cfg logic in the body or pure crate",
        ));
    }
    let instance = m.sig.receiver().is_some();
    if m.attrs
        .iter()
        .any(|a| kinds.iter().any(|k| a.path().is_ident(k)) && !matches!(a.meta, Meta::Path(_)))
    {
        return Err(invalid(
            &m,
            "method attributes take no options; metadata derives from the signature",
        ));
    }
    let kind = if kinds[0] == "virtual_method" {
        "virtual".to_owned()
    } else {
        kinds[0].to_string()
    };
    let mut names = vec![];
    let mut types = vec![];
    let mut defaults = vec![];
    let mut owner = None;
    let mut has_default = false;
    for arg in &mut m.sig.inputs {
        if let FnArg::Receiver(r) = arg {
            if r.reference.is_none() {
                return Err(invalid(r, "exported methods cannot consume self"));
            }
            continue;
        }
        let FnArg::Typed(arg) = arg else {
            unreachable!()
        };
        let Pat::Ident(pat) = arg.pat.as_ref() else {
            return Err(invalid(
                &arg.pat,
                "exported arguments must have simple names",
            ));
        };
        if tag(&arg.attrs, "owner") {
            if owner.is_some() || !instance {
                return Err(invalid(
                    &arg.ty,
                    "one #[owner] parameter is allowed on instance methods",
                ));
            }
            owner = Some((pat.ident.clone(), (*arg.ty).clone()));
            strip(&mut arg.attrs);
            continue;
        }
        let default = arg
            .attrs
            .iter()
            .find(|a| a.path().is_ident("default"))
            .map(|a| a.parse_args::<Expr>())
            .transpose()?;
        if let Some(d) = default {
            has_default = true;
            defaults.push(d)
        } else if has_default {
            return Err(invalid(arg, "default arguments must be trailing"));
        }
        names.push(pat.ident.clone());
        types.push((*arg.ty).clone());
        strip(&mut arg.attrs);
    }
    if kind == "callback" && m.sig.receiver().is_none() {
        return Err(invalid(&m, "callbacks require &mut self"));
    }
    if kind == "signal"
        && (!m.block.stmts.is_empty()
            || m.sig.receiver().is_some()
            || owner.is_some()
            || !matches!(m.sig.output, ReturnType::Default)
            || !defaults.is_empty())
    {
        return Err(invalid(
            &m,
            "signals are signatures without self, owner, defaults or return value",
        ));
    }
    if kind == "constructor" && (m.sig.receiver().is_none() || m.sig.ident != "initialize") {
        return Err(invalid(
            &m,
            "use #[constructor] fn initialize(&mut self, ...) returning () or Result<(), GString>",
        ));
    }
    strip(&mut m.attrs);
    Ok(Some(Method {
        method: m,
        kind,
        names,
        types,
        defaults,
        owner,
    }))
}
fn invoke(m: &Method, ty: &Type) -> Result<TokenStream> {
    let name = &m.method.sig.ident;
    let mut arguments = vec![];
    let mut owner_decl = TokenStream::new();
    for arg in &m.method.sig.inputs {
        match arg {
            FnArg::Receiver(_) => arguments.push(quote!(self)),
            FnArg::Typed(arg) => {
                let Pat::Ident(pat) = arg.pat.as_ref() else {
                    unreachable!()
                };
                let ident = &pat.ident;
                if m.owner.as_ref().is_some_and(|(n, _)| n == ident) {
                    let Type::Reference(reference) = arg.ty.as_ref() else {
                        return Err(invalid(arg, "#[owner] requires &mut Gd<GodotClass>"));
                    };
                    let Type::Path(path) = reference.elem.as_ref() else {
                        return Err(invalid(arg, "#[owner] requires &mut Gd<GodotClass>"));
                    };
                    if reference.mutability.is_none()
                        || !path.path.segments.last().is_some_and(|s| s.ident == "Gd")
                    {
                        return Err(invalid(arg, "#[owner] requires &mut Gd<GodotClass>"));
                    }
                    let gd = &reference.elem;
                    // Gd<Object> -> subclass must use a checked Godot cast, not FromGodot identity conversion.
                    owner_decl = quote_spanned!(arg.span()=> let mut __typed_owner: #gd = owner.clone().try_cast().expect("Rust script owner/base mismatch"););
                    arguments.push(quote!(&mut __typed_owner));
                } else {
                    arguments.push(quote!(#ident));
                }
            }
        }
    }
    Ok(quote!(#owner_decl <#ty>::#name(#(#arguments),*)))
}
fn decode(m: &Method) -> TokenStream {
    let count = m.names.len();
    let names = &m.names;
    let types = &m.types;
    let indices = 0..count;
    quote!(if args.len()!=#count{return None;} #(let #names: #types = args[#indices].try_to::<#types>().ok()?;)* )
}

pub fn script(options: Options, mut implementation: ItemImpl) -> Result<TokenStream> {
    if implementation.trait_.is_some() || !implementation.generics.params.is_empty() {
        return Err(invalid(
            &implementation,
            "#[rust_script] applies to one nongeneric inherent impl; the legacy trait API remains separate",
        ));
    }
    let ty = implementation.self_ty.clone();
    let mut methods = vec![];
    let mut constants = vec![];
    let mut cleaned = vec![];
    let own_count = implementation.items.len();
    for (index, item) in implementation
        .items
        .into_iter()
        .chain(options.handlers)
        .enumerate()
    {
        match item {
            ImplItem::Fn(original) => {
                if let Some(m) = method(original.clone())? {
                    if m.kind != "signal" && index < own_count {
                        cleaned.push(ImplItem::Fn(m.method.clone()));
                    }
                    methods.push(m);
                } else if index < own_count {
                    cleaned.push(ImplItem::Fn(original));
                }
            }
            ImplItem::Const(mut c) if tag(&c.attrs, "constant") => {
                strip(&mut c.attrs);
                constants.push(c.ident.clone());
                cleaned.push(ImplItem::Const(c));
            }
            other => {
                if index < own_count {
                    cleaned.push(other)
                }
            }
        }
    }
    implementation.items = cleaned;
    let mut seen = std::collections::HashSet::new();
    for m in &methods {
        if !seen.insert(m.method.sig.ident.to_string()) {
            return Err(invalid(&m.method, "duplicate exported method/signal name"));
        }
    }
    let mut instance_info = vec![];
    let mut static_info = vec![];
    let mut signal_info = vec![];
    let mut call_arms = vec![];
    let mut static_arms = vec![];
    let mut type_arms = vec![];
    let mut return_arms = vec![];
    let mut default_arms = vec![];
    let mut signal_type_arms = vec![];
    let mut argument_infos = vec![];
    let mut return_infos = vec![];
    let mut signal_infos = vec![];
    let mut callback_wrappers = vec![];
    let mut constructor = None;
    let mut virtual_names = vec![];
    for m in &methods {
        let ident = &m.method.sig.ident;
        let name = ident.to_string().trim_start_matches("r#").to_owned();
        let names: Vec<_> = m
            .names
            .iter()
            .map(|n| n.to_string().trim_start_matches("r#").to_owned())
            .collect();
        let types = &m.types;
        let info = quote!(crate::bridge::ScriptMethod{name:#name,arguments:&[#(#names),*]});
        if m.kind == "signal" {
            signal_infos.push(quote!(#name=>Some(vec![#(godot::register::info::PropertyInfo::new_var::<#types>(#names)),*])));
            signal_info
                .push(quote!(crate::bridge::ScriptSignal{name:#name,arguments:&[#(#names),*]}));
            signal_type_arms.push(quote!(#name=>vec![#(godot::register::info::PropertyInfo::new_var::<#types>("").variant_type),*]));
            continue;
        }
        if m.kind == "callback" {
            // Preserve the exact legacy fast-path ABI. Ordinary helper bodies stay in the inherent impl.
            let mut signature = m.method.sig.clone();
            for arg in &mut signature.inputs {
                if let FnArg::Typed(p) = arg {
                    strip(&mut p.attrs);
                }
            }
            if m.owner.is_some() {
                return Err(invalid(
                    &m.method,
                    "callbacks already receive owner; use owner_as::<T> in the body",
                ));
            }
            let args: Vec<_> = m.names.iter().collect();
            callback_wrappers.push(quote!(#signature {<#ty>::#ident(self,#(#args),*)}));
            continue;
        }
        let defaults = &m.defaults;
        let returns = if m.kind == "constructor" {
            quote!(godot::prelude::VariantType::NIL)
        } else {
            return_info(&m.method.sig.output)
        };
        let public_name = if m.kind == "constructor" {
            "_init".to_owned()
        } else {
            name.clone()
        };
        type_arms.push(quote!(#public_name=>vec![#(godot::register::info::PropertyInfo::new_var::<#types>("").variant_type),*]));
        return_arms.push(quote!(#public_name=>#returns));
        let default_types = &m.types[m.types.len() - defaults.len()..];
        default_arms.push(quote!(#public_name=>vec![#({let value:#default_types=#defaults;godot::prelude::ToGodot::to_variant(&value)}),*]));
        argument_infos.push(quote!(#public_name=>Some(vec![#(godot::register::info::PropertyInfo::new_var::<#types>(#names)),*])));
        let return_info = if m.kind == "constructor" {
            quote!({
                let mut info =
                    godot::register::info::PropertyInfo::new_var::<godot::prelude::Variant>("");
                info.usage = godot::register::info::PropertyUsageFlags::NONE;
                info
            })
        } else {
            match &m.method.sig.output {
                ReturnType::Default => quote!({
                    let mut info =
                        godot::register::info::PropertyInfo::new_var::<godot::prelude::Variant>("");
                    info.usage = godot::register::info::PropertyUsageFlags::NONE;
                    info
                }),
                ReturnType::Type(_, ty) if matches!(ty.as_ref(),Type::Tuple(t) if t.elems.is_empty()) =>
                {
                    quote!({
                        let mut info = godot::register::info::PropertyInfo::new_var::<
                            godot::prelude::Variant,
                        >("");
                        info.usage = godot::register::info::PropertyUsageFlags::NONE;
                        info
                    })
                }
                ReturnType::Type(_, ty) => {
                    quote!(godot::register::info::PropertyInfo::new_var::<#ty>(""))
                }
            }
        };
        return_infos.push(quote!(#public_name=>Some(#return_info)));
        let call = invoke(m, &ty)?;
        let decode = decode(m);
        if m.kind == "constructor" {
            if constructor.is_some() {
                return Err(invalid(&m.method, "one constructor per script"));
            }
            let initialize_result = match &m.method.sig.output {
                ReturnType::Default => quote!({#call;Ok(())}),
                ReturnType::Type(_, ty) if matches!(ty.as_ref(),Type::Tuple(t) if t.elems.is_empty()) =>
                {
                    quote!({#call;Ok(())})
                }
                _ => quote!(#call),
            };
            constructor = Some(
                quote!(fn constructor(&self)->crate::bridge::ScriptMethod{crate::bridge::ScriptMethod{name:"_init",arguments:&[#(#names),*]}} fn initialize(&mut self,owner:&mut godot::prelude::Gd<godot::classes::Object>,args:&[&godot::prelude::Variant])->Result<(),godot::prelude::GString>{let value=(||->Option<Result<(),godot::prelude::GString>>{#decode Some({#initialize_result})})();value.ok_or_else(||godot::prelude::GString::from("Invalid constructor arguments"))?}),
            );
            continue;
        }
        let void = matches!(&m.method.sig.output, ReturnType::Default)
            || matches!(&m.method.sig.output,ReturnType::Type(_,t) if matches!(t.as_ref(),Type::Tuple(t) if t.elems.is_empty()));
        let result = if void {
            quote!({#call;Some(godot::prelude::Variant::nil())})
        } else {
            quote!(Some(godot::prelude::ToGodot::to_variant(&{#call})))
        };
        if m.method.sig.receiver().is_some() {
            instance_info.push(info);
            call_arms.push(quote!(#name=>{#decode #result}));
        } else {
            if m.owner.is_some() {
                return Err(invalid(&m.method, "static methods cannot receive owner"));
            }
            static_info.push(info);
            static_arms.push(quote!(#name=>{#decode #result}));
        }
        if m.kind == "virtual" {
            virtual_names.push(name)
        }
    }
    let constant_names: Vec<_> = constants
        .iter()
        .map(|c| c.to_string().trim_start_matches("r#").to_owned())
        .collect();
    let fields = if options.fields {
        quote!(
            fn dynamic_properties(&self) -> Vec<godot::register::info::PropertyInfo> {
                <Self as crate::bridge::ScriptFields>::field_properties(self)
            }
            fn get_property(&self, name: &str) -> Option<godot::prelude::Variant> {
                <Self as crate::bridge::ScriptFields>::field_get(self, name)
            }
            fn set_property(&mut self, name: &str, value: &godot::prelude::Variant) -> bool {
                <Self as crate::bridge::ScriptFields>::field_set(self, name, value)
            }
            fn validate_property_value(
                &self,
                name: &str,
                value: &godot::prelude::Variant,
            ) -> Option<bool> {
                <Self as crate::bridge::ScriptFields>::field_accepts(self, name, value)
            }
            fn property_revert(&self, name: &str) -> Option<godot::prelude::Variant> {
                <Self as crate::bridge::ScriptFields>::field_default(name)
            }
        )
    } else {
        quote!()
    };
    let tool = options.tool;
    Ok(quote!(#implementation
        impl crate::bridge::RustObjectScript for #ty {
            #fields #constructor #(#callback_wrappers)*
            fn is_editor_tool(&self)->bool{#tool}
            fn methods(&self)->Vec<crate::bridge::ScriptMethod>{vec![#(#instance_info),*]}
            fn static_methods(&self)->Vec<crate::bridge::ScriptMethod>{vec![#(#static_info),*]}
            fn signals(&self)->Vec<crate::bridge::ScriptSignal>{vec![#(#signal_info),*]}
            fn method_argument_types(&self,name:&str)->Vec<godot::prelude::VariantType>{match name{#(#type_arms,)* _=>vec![]}}
            fn method_return_type(&self,name:&str)->godot::prelude::VariantType{match name{#(#return_arms,)* _=>godot::prelude::VariantType::NIL}}
            fn method_default_arguments(&self,name:&str)->Vec<godot::prelude::Variant>{match name{#(#default_arms,)* _=>vec![]}}
            fn signal_argument_types(&self,name:&str)->Vec<godot::prelude::VariantType>{match name{#(#signal_type_arms,)* _=>vec![]}}
            fn call_method(&mut self,owner:&mut godot::prelude::Gd<godot::classes::Object>,name:&str,args:&[&godot::prelude::Variant])->Option<godot::prelude::Variant>{match name{#(#call_arms,)* _=>None}}
            fn call_static(&self,name:&str,args:&[&godot::prelude::Variant])->Option<godot::prelude::Variant>{match name{#(#static_arms,)* _=>None}}
            fn constants(&self)->godot::builtin::VarDictionary{let mut values=godot::builtin::VarDictionary::new();#(values.set(#constant_names,&godot::prelude::ToGodot::to_variant(&Self::#constants));)*values}
            fn method_argument_info(&self,name:&str)->Option<Vec<godot::register::info::PropertyInfo>>{match name{#(#argument_infos,)* _=>None}}
            fn method_return_info(&self,name:&str)->Option<godot::register::info::PropertyInfo>{match name{#(#return_infos,)* _=>None}}
            fn signal_argument_info(&self,name:&str)->Option<Vec<godot::register::info::PropertyInfo>>{match name{#(#signal_infos,)* _=>None}}
            fn native_virtuals(&self)->Vec<&'static str>{vec![#(#virtual_names),*]}
        }
    ))
}

pub fn handlers(mut implementation: ItemImpl) -> Result<TokenStream> {
    if !implementation.generics.params.is_empty()
        || !matches!(implementation.self_ty.as_ref(),Type::Path(path) if path.path.is_ident("Script"))
    {
        return Err(invalid(
            &implementation,
            "rust_handlers requires the nongeneric Script adapter",
        ));
    }
    if implementation.trait_.is_some() {
        return Err(invalid(
            &implementation,
            "rust_handlers requires an inherent impl",
        ));
    }
    for member in &mut implementation.items {
        let ImplItem::Fn(f) = member else {
            return Err(invalid(
                member,
                "handler blocks contain #[func] methods only",
            ));
        };
        let Some(m) = method(f.clone())? else {
            return Err(invalid(f, "handler requires #[func]"));
        };
        if m.kind != "func" {
            return Err(invalid(f, "handler requires #[func]"));
        }
        *f = m.method;
    }
    Ok(quote!(#implementation))
}

pub fn fields(input: DeriveInput) -> Result<TokenStream> {
    if !input.generics.params.is_empty() {
        return Err(invalid(&input, "script fields must be nongeneric"));
    }
    let name = &input.ident;
    let Data::Struct(data) = &input.data else {
        return Err(invalid(&input, "RustScriptProperties requires a struct"));
    };
    let mut infos = vec![];
    let mut getters = vec![];
    let mut setters = vec![];
    let mut defaults = vec![];
    let mut accepts = vec![];
    for f in &data.fields {
        let Some(attr) = f.attrs.iter().find(|a| a.path().is_ident("export")) else {
            continue;
        };
        let ident = f
            .ident
            .as_ref()
            .ok_or_else(|| invalid(f, "export requires named fields"))?;
        let ty = &f.ty;
        let key = ident.to_string().trim_start_matches("r#").to_owned();
        let mut hint = quote!(godot::register::info::PropertyHint::NONE);
        let mut hint_string = String::new();
        let mut readonly = false;
        let mut custom_hint = false;
        let mut group = None;
        let mut category = None;
        if matches!(attr.meta, Meta::List(_)) {
            attr.parse_nested_meta(|meta| {
                if meta.path.is_ident("range") {
                    custom_hint = true;
                    hint = quote!(godot::register::info::PropertyHint::RANGE);
                    hint_string = meta.value()?.parse::<LitStr>()?.value();
                } else if meta.path.is_ident("hint_string") {
                    custom_hint = true;
                    hint_string = meta.value()?.parse::<LitStr>()?.value();
                } else if meta.path.is_ident("hint") {
                    custom_hint = true;
                    let value = meta.value()?.parse::<Ident>()?;
                    hint = quote!(godot::register::info::PropertyHint::#value);
                } else if meta.path.is_ident("group") {
                    group = Some(meta.value()?.parse::<LitStr>()?.value());
                } else if meta.path.is_ident("category") {
                    category = Some(meta.value()?.parse::<LitStr>()?.value());
                } else if meta.path.is_ident("read_only") {
                    readonly = true;
                } else {
                    return Err(meta
                        .error("expected range, hint, hint_string, group, category or read_only"));
                }
                Ok(())
            })?;
        }
        for (label, usage) in [(category, "CATEGORY"), (group, "GROUP")] {
            if let Some(label) = label {
                let usage = Ident::new(usage, f.span());
                infos.push(quote!({let mut info=godot::register::info::PropertyInfo::new_var::<godot::prelude::Variant>(#label);info.usage=godot::register::info::PropertyUsageFlags::#usage;info}));
            }
        }
        let usage = if readonly {
            quote!(info.usage |= godot::register::info::PropertyUsageFlags::READ_ONLY;)
        } else {
            quote!()
        };
        let override_hint = if custom_hint {
            quote!(info.hint_info=godot::register::info::PropertyHintInfo{hint:#hint,hint_string:#hint_string.into()};)
        } else {
            quote!()
        };
        infos.push(quote_spanned!(f.span()=>{#[allow(unused_mut)]let mut info=godot::register::info::PropertyInfo::new_export::<#ty>(#key);#override_hint #usage info}));
        getters.push(
            quote_spanned!(f.span()=>#key=>Some(godot::prelude::ToGodot::to_variant(&self.#ident))),
        );
        accepts.push(quote_spanned!(f.span()=>#key=>Some(value.try_to::<#ty>().is_ok())));
        // READ_ONLY is an Inspector hint; storage restoration must remain possible.
        setters.push(quote_spanned!(f.span()=>#key=>match value.try_to::<#ty>(){Ok(value)=>{self.#ident=value;true},Err(_)=>false}));
        defaults.push(quote_spanned!(f.span()=>#key=>Some(godot::prelude::ToGodot::to_variant(&Self::default().#ident))));
    }
    Ok(quote!(impl crate::bridge::ScriptFields for #name {
        fn field_properties(&self)->Vec<godot::register::info::PropertyInfo>{vec![#(#infos),*]}
        fn field_get(&self,name:&str)->Option<godot::prelude::Variant>{match name{#(#getters,)* _=>None}}
        fn field_set(&mut self,name:&str,value:&godot::prelude::Variant)->bool{match name{#(#setters,)* _=>false}}
        fn field_default(name:&str)->Option<godot::prelude::Variant>{match name{#(#defaults,)* _=>None}}
        fn field_accepts(&self,name:&str,value:&godot::prelude::Variant)->Option<bool>{match name{#(#accepts,)* _=>None}}
    }))
}
