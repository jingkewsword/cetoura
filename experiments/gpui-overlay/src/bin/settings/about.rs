use super::*;
use gpui::{Image, ImageFormat, Img, img};
use std::sync::{Arc, OnceLock};

const REPOSITORY: &str = "https://github.com/jingkewsword/cetoura";

// The same geometry as the window icon, rasterized offline. Match the physical
// pixel grid so the renderer needn't minify a 256px texture on each draw.
macro_rules! logo_frames {
    ($($side:literal),+ $(,)?) => {
        [$(($side, include_bytes!(concat!("../../../../../assets/settings/whale-", stringify!($side), ".png")) as &[u8], OnceLock::new())),+]
    };
}

type Frame = (u32, &'static [u8], OnceLock<Arc<Image>>);
static FRAMES: [Frame; 22] = logo_frames![
    34, 43, 51, 60, 68, 77, 80, 85, 94, 100, 102, 119, 120, 136, 140, 160, 180, 200, 220, 240, 280,
    320,
];

pub(super) fn logo(size: f32, window: &Window) -> Img {
    let scale = window.scale_factor();
    let physical = (size * scale).round() as u32;
    let (_, data, cache) = FRAMES
        .iter()
        .min_by_key(|(side, ..)| side.abs_diff(physical))
        .unwrap();
    let bitmap = cache.get_or_init(|| Arc::new(Image::from_bytes(ImageFormat::Png, data.to_vec())));
    img(Arc::clone(bitmap))
        .flex_none()
        .size(px(physical as f32 / scale))
}

impl Editor {
    pub(super) fn about_page(&self, window: &Window, cx: &mut Context<Self>) -> Div {
        let visible = self.branding.visible.clone();
        let scroll = self.tool_scroll.clone();
        let identity = div()
            .on_children_prepainted(move |children, window, _| {
                let view = scroll.bounds();
                // First two children are the original icon and product name.
                // Use their actual clipped extent, including after a resize or Page Down.
                if let [mark, name, ..] = children.as_slice() {
                    let in_view = mark.bottom() > view.top() && name.top() < view.bottom();
                    if visible.replace(in_view) != in_view {
                        window.on_next_frame(|window, _| window.refresh());
                    }
                }
            })
            .flex()
            .flex_col()
            .items_center()
            .pt(px(6.))
            .pb(px(19.))
            .gap(px(9.))
            .child(logo(80., window))
            .child(
                div()
                    .mt(px(7.))
                    .text_size(px(27.))
                    .line_height(px(38.))
                    .font_weight(FontWeight::BOLD)
                    .child("鲸尾 Cetoura"),
            )
            .child(
                hint(format!("版本 {}", self.saved.version))
                    .rounded_full()
                    .bg(rgb(0xeff4fa))
                    .px(px(12.))
                    .py(px(2.)),
            )
            .child(
                div()
                    .mt(px(8.))
                    .text_color(rgb(MUTED))
                    .child("Windows 语音输入 · 本地识别与在线转写"),
            )
            .child(self.link("privacy", "数据与隐私", cx))
            .child(
                self.button("github", cx, |_, cx| cx.open_url(REPOSITORY))
                    .aria_label("在浏览器中打开鲸尾的 GitHub 项目")
                    .h(px(34.))
                    .gap(px(8.))
                    .px(px(10.))
                    .font_family("Segoe UI")
                    .text_color(rgb(ACCENT))
                    .hover(|s| s.bg(rgb(TINT)))
                    .child("github.com/jingkewsword/cetoura")
                    .child(icon("\u{e8a7}").text_size(px(13.))),
            );
        let notices = panel()
            .child(row(
                "快速设置",
                "选择听写服务和文字整理方式。",
                self.command("quick", "重新打开快速设置", cx),
            ))
            .child(divider())
            .child(row(
                "开源许可",
                "鲸尾以 MIT 许可证发布。",
                self.command("license", "查看许可证", cx),
            ))
            .child(divider())
            .child(row(
                "第三方组件",
                "组件来源、许可证与源码获取方式。",
                self.command("third_party", "查看说明", cx),
            ));
        div()
            .flex()
            .flex_col()
            .items_center()
            .child(identity)
            .child(div().w_full().max_w(px(510.)).child(notices))
    }

    pub(super) fn document_page(&self) -> Div {
        panel()
            .py(px(16.))
            .text_size(px(14.))
            .line_height(px(22.))
            .children(
                self.tools
                    .document
                    .lines()
                    .map(|line| div().flex_none().min_h(px(12.)).child(line.to_owned())),
            )
    }
}
