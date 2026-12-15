fn main() {
    if std::env::var_os("CARGO_CFG_WINDOWS").is_some() {
        println!("cargo:rerun-if-changed=cetoura.rc");
        println!("cargo:rerun-if-changed=../../assets/icon.ico");
        embed_resource::compile("cetoura.rc", embed_resource::NONE)
            .manifest_required()
            .expect("embed the Cetoura icon into both GPUI executables");
    }
}
