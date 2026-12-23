use super::*;
use serde_json::{Value, json};
use std::collections::BTreeSet;

#[derive(Default)]
pub(super) struct Records {
    pub levels: HashMap<usize, i32>,
    pub bands: HashMap<usize, i32>,
    pub waiting: bool,
    monitoring: bool,
    pub meter_visible: std::rc::Rc<std::cell::Cell<bool>>,
    rows: Vec<Value>,
    total: usize,
    page: usize,
    selected: BTreeSet<String>,
    text: String,
    inventory: Vec<Value>,
}

fn field(row: &Value, key: &str) -> String {
    row[key].as_str().unwrap_or("").to_owned()
}

impl Editor {
    pub(super) fn poll_meters(&mut self) {
        let visible = self.window_icons.visible()
            && self.tools.page.is_none()
            && self.tools.question.is_none()
            && self.pending.is_none()
            && self.records.meter_visible.get();
        if self.records.waiting || (!visible && !self.records.monitoring) {
            return;
        }
        let indices = if !visible {
            vec![]
        } else if self.selecting_device {
            (0..self.draft.devices.len()).collect()
        } else {
            vec![self.draft.device as usize]
        };
        self.records.monitoring = visible;
        self.records.waiting = tools::send("levels", json!({"indices":indices})).is_ok();
    }

    pub(super) fn meter(&self, id: usize) -> Div {
        let n = *self.records.levels.get(&id).unwrap_or(&-2);
        let el = div()
            .flex_none()
            .w(px(90.))
            .text_size(px(12.))
            .text_color(rgb(MUTED));
        if n < 0 {
            return el.child(if n == -1 {
                "不可用 / 占用"
            } else {
                "等待输入"
            });
        }
        let (color, label) = match self.records.bands.get(&id).copied().unwrap_or(-1) {
            0 => (0xb8c7dc, "无输入"),
            1 => (0x96b7da, "偏低"),
            2 => (0x199b78, "适中"),
            3 => (0xe6aa2e, "偏高"),
            4 => (0xdc4949, "满幅"),
            _ => (0x199b78, "电平"),
        };
        div()
            .flex()
            .items_center()
            .gap(px(8.))
            .child(
                el.h(px(7.)).rounded_full().bg(rgb(LINE)).child(
                    div()
                        .h_full()
                        .rounded_full()
                        .bg(rgb(color))
                        .w(px(n.clamp(0, 100) as f32 * 0.9)),
                ),
            )
            .child(div().w(px(44.)).text_size(px(12.)).child(label))
    }

    pub(super) fn record_response(&mut self, patch: &mut protocol::Patch) {
        if let Some(words) = patch.imported_words.take() {
            self.draft.active_mut().online_hotwords = words;
            self.inputs.remove("profile_hotwords");
        }
        if let Some(rows) = patch.history.take() {
            self.records.page = patch.history_page;
            self.records.total = patch.history_total;
            self.records.rows = rows;
            self.records.text.clear();
            self.open_tool("history");
        }
        if patch.deleted {
            self.records.selected.clear();
            self.tools.review = Default::default();
        }
        if let Some(text) = patch.history_text.take() {
            self.records.text = text;
        }
        if let Some(rows) = patch.inventory.take() {
            self.records.inventory = rows;
        }
        if let Some(lines) = patch.overview.take() {
            self.saved.overview = lines;
        }
    }

    pub(super) fn list_history(&mut self, page: usize) {
        self.tool_request("history", json!({"op":"list","page":page}));
    }
    fn history_op(&mut self, op: &str) {
        self.tool_request("history", json!({"op":op,"ids":self.records.selected}));
    }

    pub(super) fn workbar(&self, cx: &mut Context<Self>) -> Div {
        div()
            .flex()
            .items_center()
            .gap(px(16.))
            .px(px(24.))
            .py(px(10.))
            .border_b_1()
            .border_color(rgb(LINE))
            .child(
                self.button("latest", cx, |s, cx| s.request("review", cx))
                    .text_color(rgb(ACCENT))
                    .child("整理上一段"),
            )
            .child(
                self.button("history-list", cx, |s, _| {
                    s.records.selected.clear();
                    s.list_history(0)
                })
                .text_color(rgb(ACCENT))
                .child("听写历史"),
            )
            .child(hint("仅显示已授权保存的记录"))
    }

    pub(super) fn history_page(&self, cx: &mut Context<Self>) -> Div {
        let r = &self.records;
        let mut bar = div()
            .flex()
            .flex_wrap()
            .gap(px(8.))
            .items_center()
            .child(hint(format!(
                "共 {} 条 · 已选 {}",
                r.total,
                r.selected.len()
            )));
        for (op, label) in [
            ("copy", "按时间复制"),
            ("review", "合并整理"),
            ("view", "原文与定稿"),
            ("play", "播放"),
            ("decode", "重识别…"),
            ("delete", "删除…"),
        ] {
            bar = bar.child(
                self.button(format!("op-{op}"), cx, move |s, _| s.history_op(op))
                    .bg(rgb(if op == "copy" { ACCENT } else { TINT }))
                    .text_color(rgb(if op == "copy" { WHITE } else { ACCENT }))
                    .px(px(9.))
                    .py(px(6.))
                    .child(label),
            );
        }
        let mut page = panel()
            .gap(px(10.))
            .py(px(12.))
            .child(bar)
            .when(!r.text.is_empty(), |el| {
                el.child(
                    self.button("copy-history-text", cx, |s, _| {
                        s.tool_request("history", json!({"op":"copy_text","text":s.records.text}))
                    })
                    .text_color(rgb(ACCENT))
                    .child("复制当前预览"),
                )
                .child(div().bg(rgb(TINT)).p(px(12.)).child(r.text.clone()))
            })
            .child(
                div()
                    .flex()
                    .gap(px(15.))
                    .child(
                        self.button("prev-history", cx, |s, _| {
                            s.list_history(s.records.page.saturating_sub(1))
                        })
                        .child("上一页"),
                    )
                    .child(hint(format!("第 {} 页", r.page + 1)))
                    .child(
                        self.button("next-history", cx, |s, _| {
                            s.list_history(s.records.page + 1)
                        })
                        .child("下一页"),
                    )
                    .child(
                        self.button("clear-selection", cx, |s, _| s.records.selected.clear())
                            .child("取消选择"),
                    ),
            );
        for row in &r.rows {
            let id = field(row, "id");
            let selected = r.selected.contains(&id);
            let key = id.clone();
            let mut line = div()
                .flex()
                .items_center()
                .gap(px(10.))
                .child(
                    self.button(format!("select-{id}"), cx, move |s, _| {
                        if !s.records.selected.remove(&key) {
                            s.records.selected.insert(key.clone());
                        }
                    })
                    .bg(rgb(if selected { ACCENT } else { TINT }))
                    .text_color(rgb(if selected { WHITE } else { ACCENT }))
                    .px(px(10.))
                    .py(px(5.))
                    .child(if selected { "已选" } else { "选择" }),
                )
                .child(
                    hint(format!(
                        "{}  {}  {}",
                        id,
                        field(row, "state"),
                        if row["audio"] == true {
                            "有录音"
                        } else {
                            ""
                        }
                    ))
                    .flex_1(),
                );
            if !field(row, "text").is_empty() {
                line = line.child(
                    self.button(format!("copy-{id}"), cx, move |s, _| {
                        s.tool_request("history", json!({"op":"copy","ids":[id]}))
                    })
                    .text_color(rgb(ACCENT))
                    .child("复制"),
                );
            }
            page = page.child(divider()).child(line).child(field(row, "text"));
        }
        page
    }

    pub(super) fn storage_rows(&self, cx: &mut Context<Self>) -> Div {
        let mut rows = panel().child(
            self.button("inventory", cx, |s, _| s.tool_request("data", json!({})))
                .py(px(12.))
                .text_color(rgb(ACCENT))
                .child("查看或刷新位置与容量"),
        );
        for item in &self.records.inventory {
            let key = field(item, "key");
            let open = key.clone();
            rows = rows
                .child(divider())
                .child(row(
                    field(item, "name"),
                    field(item, "info"),
                    div()
                        .flex()
                        .gap(px(12.))
                        .child(
                            self.button(format!("open-{key}"), cx, move |s, _| {
                                s.tool_request("data", json!({"key":open,"open":true}))
                            })
                            .text_color(rgb(ACCENT))
                            .child("打开"),
                        )
                        .child(
                            self.button(format!("clear-{key}"), cx, move |s, _| {
                                s.tool_request("data", json!({"key":key}))
                            })
                            .text_color(rgb(0xb33922))
                            .child("清除…"),
                        ),
                ))
                .child(hint(field(item, "path")).pb(px(10.)));
        }
        rows.child(
            self.button("clear-draft", cx, |s, _| {
                s.tool_request("data", json!({"key":"draft"}))
            })
            .text_color(rgb(ACCENT))
            .py(px(12.))
            .child("清除托盘定稿与整理缓存…"),
        )
    }
}
