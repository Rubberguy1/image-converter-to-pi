//! The window's icon, drawn here so the program stays a single file.

use eframe::egui::IconData;

const ART: [&str; 16] = [
    "................",
    "..aaaaaaaaaaaa..",
    ".aaaaaaaaaaaaaa.",
    ".aa..........aa.",
    ".aa...gggg...aa.",
    ".aa..gggggg..aa.",
    ".aa.gggggggg.aa.",
    ".aa.gg.gg.gg.aa.",
    ".aa.gg.gg.gg.aa.",
    ".aa.gggggggg.aa.",
    ".aa.gggggggg.aa.",
    ".aa..gg..gg..aa.",
    ".aa..gg..gg..aa.",
    ".aaaaaaaaaaaaaa.",
    "..aaaaaaaaaaaa..",
    "................",
];

pub fn icon() -> IconData {
    const K: usize = 4;
    let side = ART.len() * K;
    let px = |i: usize| {
        let (x, y) = (i % side / K, i / side / K);
        let c = match ART[y].as_bytes()[x] {
            b'a' => crate::theme::ACCENT,
            b'g' => crate::theme::GREEN,
            _ if (2..14).contains(&x) && (2..14).contains(&y) => crate::theme::BG,
            _ => eframe::egui::Color32::TRANSPARENT,
        };
        c.to_array()
    };
    IconData { rgba: (0..side * side).flat_map(px).collect(), width: side as u32, height: side as u32 }
}
