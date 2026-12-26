//! Rosé Pine Dawn / Moon。由 GPUI 订阅桌面门户，颜色随窗口外观一起切换。

use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use gpui_kit::component::{Theme, ThemeMode};
use gpui_kit::{px, rgb, App, Hsla, Pixels, Window};

fn parse_radius(value: &str) -> Option<Pixels> {
    let r = value.trim().parse::<f32>().ok()?;
    (0.0..=32.0).contains(&r).then(|| px(r))
}

/// 桌面同步程序保存的是 Kirigami 的逻辑像素，GPUI 自己处理各屏幕的缩放。
fn radius_override() -> Option<Pixels> {
    if let Some(r) = std::env::var("MINIME_UI_RADIUS").ok().and_then(|s| parse_radius(&s)) {
        return Some(r);
    }
    parse_radius(&std::fs::read_to_string(config_dir()?.join("minime/appearance/radius")).ok()?)
}

fn config_dir() -> Option<PathBuf> {
    std::env::var_os("XDG_CONFIG_HOME")
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|s| PathBuf::from(s).join(".config")))
}

fn appearance_command() -> Option<PathBuf> {
    let path = PathBuf::from(std::env::var_os("HOME")?).join(".local/bin/minime-appearance");
    let meta = path.metadata().ok()?;
    (meta.is_file() && meta.permissions().mode() & 0o111 != 0).then_some(path)
}

fn parse_font_size(config: &str) -> Option<u8> {
    config.lines().find_map(|line| {
        let (key, value) = line.split_once('=')?;
        if key.trim() != "Font" {
            return None;
        }
        let size = value.trim().trim_matches('"').split_whitespace().last()?;
        size.parse::<u8>().ok().filter(|&n| n > 0)
    })
}

/// 仅当用户已安装外观同步程序时显示字号调节。打开设置时只读，不触发重载。
pub fn candidate_font_size() -> Option<u8> {
    appearance_command()?;
    let path = config_dir()?.join("fcitx5/conf/classicui.conf");
    let config = std::fs::read_to_string(path).unwrap_or_default();
    Some(parse_font_size(&config).unwrap_or(12))
}

pub fn set_candidate_font_size(size: u8) -> bool {
    let Some(path) = appearance_command() else { return false };
    Command::new(path)
        .arg("--font-size")
        .arg(size.to_string())
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .status()
        .is_ok_and(|status| status.success())
}

/// 自绘内容和 gpui-kit 组件共享同一套颜色与圆角。
pub struct Palette {
    pub canvas: Hsla,
    pub surface: Hsla,
    pub raised: Hsla,
    pub sidebar: Hsla,
    pub hover: Hsla,
    pub tint: Hsla,
    pub border: Hsla,
    pub input: Hsla,
    pub text: Hsla,
    pub subtle: Hsla,
    pub primary: Hsla,
    pub on_primary: Hsla,
    pub success: Hsla,
    pub warning: Hsla,
    pub error: Hsla,
    pub radius: Pixels,
    pub panel_radius: Pixels,
    radius_override: Option<Pixels>,
    radius_checked: Instant,
}

impl Palette {
    pub fn for_window(window: &Window, cx: &mut App) -> Self {
        let mode: ThemeMode = window.appearance().into();
        let ui = Self::install(mode, radius_override(), cx);
        if std::env::var_os("MINIME_DEBUG_APPEARANCE").is_some() {
            let name = if mode.is_dark() { "Moon" } else { "Dawn" };
            eprintln!("MinIME UI theme={name} scale={} radius={:?}", window.scale_factor(), ui.radius);
        }
        ui
    }

    pub fn refresh_radius(&mut self, cx: &mut App) {
        if self.radius_checked.elapsed() < Duration::from_secs(1) {
            return;
        }
        self.radius_checked = Instant::now();
        let radius = radius_override();
        if radius != self.radius_override {
            *self = Self::install(Theme::global(cx).mode, radius, cx);
        }
    }

    fn install(mode: ThemeMode, radius: Option<Pixels>, cx: &mut App) -> Self {
        // change 先载入对应模式的默认值。update 再同步颜色、组件 token 和底层滚动条。
        Theme::change(mode, None, cx);
        Theme::update(cx, |t| {
            let color = |dawn, moon| Hsla::from(rgb(if mode.is_dark() { moon } else { dawn }));
            if let Some(r) = radius {
                t.radius = r;
                t.radius_lg = r;
                // window_corner_radii 仅在客户端装饰且未贴边的角生效；KWin 负责原生外框。
                t.window_radius = r;
            } else {
                // 默认主题文件未指定圆角，change 会保留旧值。删除覆盖文件时恢复组件的默认值。
                let defaults = Theme::default();
                t.radius = defaults.radius;
                t.radius_lg = defaults.radius_lg;
                t.window_radius = defaults.window_radius;
            }

            let ui = Self {
                canvas: color(0xfaf4ed, 0x232136),
                surface: color(0xfffaf3, 0x2a273f),
                raised: color(0xffffff, 0x393552),
                sidebar: color(0xede3d8, 0x1e1c2e),
                hover: color(0xf4ede8, 0x2a283e),
                tint: color(0xf2e9e1, 0x393552),
                border: color(0xdfdad9, 0x44415a),
                input: color(0xcecacd, 0x56526e),
                text: color(0x3d3859, 0xe0def4),
                subtle: color(0x615b7e, 0xaaa6c2),
                primary: color(0x286983, 0xea9a97),
                on_primary: color(0xffffff, 0x232136),
                success: color(0x286983, 0x9ccfd8),
                warning: color(0xc27d1c, 0xf6c177),
                error: color(0x9e4c66, 0xeb6f92),
                radius: t.radius,
                panel_radius: t.radius_lg,
                radius_override: radius,
                radius_checked: Instant::now(),
            };

            t.background = ui.canvas;
            t.foreground = ui.text;
            t.border = ui.border;
            t.sidebar = ui.sidebar;
            t.title_bar = ui.canvas;
            t.title_bar_border = ui.border;
            t.window_border = ui.border;
            t.popover = ui.raised;
            t.popover_foreground = ui.text;
            t.muted = ui.hover;
            t.muted_foreground = ui.subtle;
            t.accent = ui.tint;
            t.accent_foreground = ui.text;
            t.primary = ui.primary;
            t.primary_foreground = ui.on_primary;
            t.primary_hover = color(0x225d75, 0xf0aca8);
            t.primary_active = color(0x1c4f64, 0xd78484);
            t.secondary = ui.tint;
            t.secondary_foreground = ui.text;
            t.secondary_hover = ui.border;
            t.secondary_active = ui.input;
            t.danger = ui.error;
            t.danger_foreground = ui.on_primary;
            t.danger_hover = color(0x913e58, 0xf28ba7);
            t.danger_active = color(0x7e364c, 0xe76b8e);
            t.success = ui.success;
            t.warning = ui.warning;
            t.input = ui.input;
            t.caret = ui.primary;
            t.selection = color(0xdfdad9, 0x56526e);
            t.ring = color(0x886fa3, 0xc4a7e7);
            t.switch = color(0xbcb7c4, 0x827e9b);
            t.switch_thumb = ui.on_primary;
            t.scrollbar_thumb = ui.input;
            t.scrollbar_thumb_hover = ui.subtle;

            t.button = ui.canvas;
            t.button_foreground = ui.text;
            t.button_hover = ui.tint;
            t.button_active = ui.border;
            t.button_primary = t.primary;
            t.button_primary_foreground = t.primary_foreground;
            t.button_primary_hover = t.primary_hover;
            t.button_primary_active = t.primary_active;
            t.button_secondary = t.secondary;
            t.button_secondary_foreground = t.secondary_foreground;
            t.button_secondary_hover = t.secondary_hover;
            t.button_secondary_active = t.secondary_active;
            t.button_danger = t.danger;
            t.button_danger_foreground = t.danger_foreground;
            t.button_danger_hover = t.danger_hover;
            t.button_danger_active = t.danger_active;
            ui
        })
    }
}

#[cfg(test)]
mod tests {
    use super::{parse_font_size, parse_radius, px};

    #[test]
    fn candidate_font_ignores_menu_and_commented_fonts() {
        let config = "#Font=Sans 18\nMenuFont=Sans 11\nFont = Noto Sans CJK SC 14\n";
        assert_eq!(parse_font_size(config), Some(14));
        assert_eq!(parse_font_size(r#"Font="Source Han Sans 12""#), Some(12));
        assert_eq!(parse_font_size("Font=Sans\nTrayFont=Sans 13"), None);
        assert_eq!(parse_font_size("Font=Sans 0"), None);
    }

    #[test]
    fn radius_is_logical_and_allows_square_corners() {
        assert_eq!(parse_radius("0\n"), Some(px(0.)));
        assert_eq!(parse_radius("5\n"), Some(px(5.)));
        assert_eq!(parse_radius(" 4.5 "), Some(px(4.5)));
        for invalid in ["", "NaN", "-1", "inf", "500", "5px"] {
            assert_eq!(parse_radius(invalid), None);
        }
    }
}
