//! Builds the matrix library into the program (feature "hardware").

use std::{env, path::Path};

// What the library's own Makefile compiles, minus fonts and streaming files.
const SOURCES: [&str; 11] = [
    "bdf-font.cc",
    "framebuffer.cc",
    "gpio.cc",
    "graphics.cc",
    "led-matrix.cc",
    "multiplex-mappers.cc",
    "options-initialize.cc",
    "pixel-mapper.cc",
    "thread.cc",
    "rp1/rp1_pio_backend.cc",
    "rp1/rp1_rio_backend.cc",
];

fn main() {
    println!("cargo::rerun-if-changed=build.rs");
    println!("cargo::rerun-if-changed=src/panel");
    println!("cargo::rerun-if-env-changed=RGB_MATRIX_DIR");
    if env::var_os("CARGO_FEATURE_HARDWARE").is_none() {
        return;
    }
    let dir = env::var("RGB_MATRIX_DIR").unwrap_or_else(|_| "../vendor/rpi-rgb-led-matrix".into());
    let lib = Path::new(&dir).join("lib");
    assert!(
        lib.join("led-matrix.cc").is_file(),
        "the matrix library isn't in {dir}: run native/engine/fetch-library.sh, or set RGB_MATRIX_DIR"
    );
    println!("cargo::rerun-if-changed={dir}");

    let with_flags = |build: &mut cc::Build| {
        build
            .include(Path::new(&dir).join("include"))
            .include(&lib)
            .include(lib.join("rp1/rp1_pio_vendor/piolib/include"))
            .include(lib.join("rp1/rp1_pio_vendor/include"))
            .define("DEFAULT_HARDWARE", "\"regular\"")
            // Its inner loop has to keep up with the panel, also in a debug build.
            .opt_level(3)
            .warnings(false);
    };
    let mut c = cc::Build::new();
    with_flags(&mut c);
    c.file(lib.join("hardware-mapping.c"))
        .file("src/panel/pio.c")
        .compile("rgbmatrix_c");

    let mut cpp = cc::Build::new();
    with_flags(&mut cpp);
    cpp.cpp(true)
        .std("c++11")
        .flag("-fno-exceptions")
        .files(SOURCES.map(|f| lib.join(f)))
        .file("src/panel/matrix.cc")
        .compile("rgbmatrix");
    // The C++ part uses the C part, so that has to come after it on the command line.
    println!("cargo::rustc-link-lib=static=rgbmatrix_c");
}
