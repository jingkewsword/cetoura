fn main() {
    if std::env::var_os("CARGO_CFG_WINDOWS").is_some() {
        println!("cargo:rerun-if-changed=cetoura.rc");
        println!("cargo:rerun-if-changed=../../assets/icon.ico");
        println!("cargo:rerun-if-changed=settings.rc");
        println!("cargo:rerun-if-changed=../../assets/settings/whale.ico");
        embed_resource::compile_for(
            "cetoura.rc",
            &["cetoura-gpui-overlay"],
            embed_resource::NONE,
        )
        .manifest_required()
        .expect("embed the Cetoura icon into the overlay");
        embed_resource::compile_for("settings.rc", &["cetoura-settings"], embed_resource::NONE)
            .manifest_required()
            .expect("embed the multi-resolution settings icon");
    }
}
