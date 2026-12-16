use super::*;
use gpui::{Image, ImageFormat, Img, img};
use std::sync::{Arc, LazyLock};

const REPOSITORY: &str = "https://github.com/jingkewsword/cetoura";

pub(super) fn logo(size: f32) -> Img {
    static LOGO: LazyLock<Arc<Image>> = LazyLock::new(|| {
        Arc::new(Image::from_bytes(
            ImageFormat::Ico,
            include_bytes!("../../../../../assets/icon.ico").to_vec(),
        ))
    });
    img(Arc::clone(&LOGO)).flex_none().size(px(size))
}

impl Editor {
    pub(super) fn about_page(&self, cx: &mut Context<Self>) -> Div {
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
            .pt(px(18.))
            .pb(px(30.))
            .gap(px(9.))
            .child(logo(80.))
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
