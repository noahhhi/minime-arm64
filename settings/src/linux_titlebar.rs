//! 仅在 Linux 合成器要求客户端装饰时使用。按钮位置来自桌面门户，能力来自当前窗口。

use gpui_kit::component::{
    h_flex, tooltip::Tooltip, window_corner_radii, Icon, IconName, InteractiveElementExt, Sizable,
};
use gpui_kit::prelude::FluentBuilder;
use gpui_kit::*;

use crate::appearance::Palette;

fn visible_buttons(
    side: [Option<WindowButton>; MAX_BUTTONS_PER_SIDE],
    supported: WindowControls,
) -> impl Iterator<Item = WindowButton> {
    side.into_iter().flatten().filter(move |button| match button {
        WindowButton::Minimize => supported.minimize,
        WindowButton::Maximize => supported.maximize,
        WindowButton::Close => true,
    })
}

fn control(button: WindowButton, maximized: bool, ui: &Palette) -> impl IntoElement {
    let (icon, label) = match button {
        WindowButton::Minimize => (IconName::ChevronDown, "最小化"),
        WindowButton::Maximize if maximized => (IconName::Minimize, "还原"),
        WindowButton::Maximize => (IconName::ChevronUp, "最大化"),
        WindowButton::Close => (IconName::Close, "关闭"),
    };
    let (hover, pressed, foreground) = if button == WindowButton::Close {
        (ui.error, ui.error, ui.on_primary)
    } else {
        (ui.border, ui.input, ui.text)
    };
    h_flex()
        .id(button.id())
        .role(Role::Button)
        .aria_label(label)
        .tooltip(move |window, cx| Tooltip::new(label).build(window, cx))
        .justify_center()
        .size(px(26.))
        .rounded_full()
        .bg(ui.tint)
        .hover(move |s| s.bg(hover).text_color(foreground))
        .active(move |s| s.bg(pressed).text_color(foreground))
        .on_mouse_down(MouseButton::Left, |_, window, cx| {
            window.prevent_default();
            cx.stop_propagation();
        })
        .on_click(move |_, window, cx| {
            cx.stop_propagation();
            match button {
                WindowButton::Minimize => window.minimize_window(),
                WindowButton::Maximize => window.zoom_window(),
                WindowButton::Close => window.remove_window(),
            }
        })
        .child(Icon::new(icon).with_size(px(18.)))
}

pub(super) fn titlebar(ui: &Palette, font: SharedString, window: &mut Window, cx: &mut App) -> impl IntoElement {
    let radii = window_corner_radii(window, cx);
    let layout = cx.button_layout().unwrap_or_else(WindowButtonLayout::linux_default);
    let mut supported = window.window_controls();
    supported.minimize &= window.is_minimizable();
    supported.maximize &= window.is_resizable();
    let maximized = window.is_maximized();
    let buttons = |side| {
        h_flex()
            .gap(px(8.))
            .children(visible_buttons(side, supported).map(|button| control(button, maximized, ui)))
    };

    // 等待真实拖动后再交给合成器，避免鼠标轻微抖动吞掉双击。
    let press = window.use_state(cx, |_, _| None::<Point<Pixels>>);
    h_flex()
        .id("linux-titlebar")
        .flex_shrink_0()
        .justify_between()
        .h(px(40.))
        .px(px(10.))
        .rounded_tl(radii.top_left)
        .rounded_tr(radii.top_right)
        .bg(ui.canvas)
        .border_b_1()
        .border_color(ui.border)
        .on_mouse_down(
            MouseButton::Left,
            window.listener_for(&press, |start, ev: &MouseDownEvent, _, _| *start = Some(ev.position)),
        )
        .on_mouse_up(
            MouseButton::Left,
            window.listener_for(&press, |start, _, _, _| *start = None),
        )
        .on_mouse_up_out(
            MouseButton::Left,
            window.listener_for(&press, |start, _, _, _| *start = None),
        )
        .on_mouse_move(window.listener_for(&press, |start, ev: &MouseMoveEvent, window, _| {
            if ev.dragging() && start.is_some_and(|p| (ev.position - p).magnitude() >= 3.) {
                *start = None;
                window.start_window_move();
            }
        }))
        .when(supported.maximize, |bar| {
            bar.on_double_click(|_, window, _| window.zoom_window())
        })
        .when(supported.window_menu, |bar| {
            bar.on_mouse_down(MouseButton::Right, |ev, window, _| window.show_window_menu(ev.position))
        })
        .child(
            h_flex()
                .absolute()
                .left_0()
                .top_0()
                .size_full()
                .justify_center()
                .font_family(font)
                .font_weight(FontWeight::MEDIUM)
                .text_size(px(13.))
                .child("MinIME 设置"),
        )
        .child(buttons(layout.left))
        .child(buttons(layout.right))
}

#[cfg(test)]
mod tests {
    use super::{visible_buttons, WindowButton, WindowButtonLayout, WindowControls};

    #[test]
    fn respects_desktop_order_and_compositor_capabilities() {
        let layout = WindowButtonLayout::parse("close,maximize:minimize").unwrap();
        let mut caps = WindowControls::default();
        let left = |caps| visible_buttons(layout.left, caps).collect::<Vec<_>>();
        assert_eq!(left(caps), [WindowButton::Close, WindowButton::Maximize]);
        caps.minimize = false;
        assert_eq!(visible_buttons(layout.right, caps).next(), None);
        caps.maximize = false;
        assert_eq!(left(caps), [WindowButton::Close]);
    }
}
