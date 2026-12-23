mod meter;

#[no_mangle]
pub extern "C" fn cetoura_abi() -> u32 {
    8
}

mod desktop;
mod focus;
