use super::*;
use gpui::PathPromptOptions;
use gpui_kit::component::input::{Input, InputEvent, Textarea};
use serde_json::{Value, json};
use std::io::Write;

pub(super) struct Question {
    pub cancel: FocusHandle,
    pub action: &'static str,
    pub label: String,
    pub message: String,
    pub merge: bool,
}

#[derive(Default)]
pub(super) struct Tools {
    pub page: Option<(&'static str, &'static str)>,
    pub question: Option<Question>,
    words: protocol::WordPage,
    editing: Option<usize>,
    input: Option<Entity<InputState>>,
    pub review: protocol::Review,
    result: String,
    preview: Option<Entity<TextareaState>>,
    pub(super) document: String,
}

impl Tools {
    pub(super) fn document_open(&self) -> bool {
        matches!(self.page, Some(("license" | "third_party", _)))
    }
}

pub(super) fn send(action: &str, values: Value) -> std::io::Result<()> {
    let mut out = std::io::stdout().lock();
    writeln!(
        out,
        "{}",
        json!({"protocol":3, "action":action, "settings":values})
    )?;
    out.flush()
}

impl Editor {
    fn has_edited_preview(&self, cx: &Context<Self>) -> bool {
        self.tools.preview.as_ref().is_some_and(|preview| {
            preview.read(cx).value().to_string() != self.tools.result
        })
    }

    pub(super) fn navigate(&mut self, page: &str, cx: &mut Context<Self>) {
        // This is an asynchronous invalidation, not a response to a pending command.
        if page == "expire_review" {
            let edited = self.has_edited_preview(cx);
            self.tools.review = Default::default();
            self.tools.result.clear();
            if !edited {
                self.tools.preview = None;
            }
            if self.tools.page.is_some_and(|(tool, _)| tool == "review") {
                self.notice = Some((if edited {
                    "原文已清除，手改预览仍可选中复制。".into()
                } else {
                    "原文已清除。".into()
                }, false));
            }
            return;
        }
        if self.pending.is_some() || self.tools.question.is_some() || self.quick.is_some() {
            return;
        }
        if matches!(page, "review" | "retry_review") && self.has_edited_preview(cx) {
            self.open_tool("review");
            self.notice = Some(("请先保留已修改的预览，再载入新一段。".into(), false));
            return;
        }
        match page {
            "manage_words" => {
                self.go("dictionary");
                self.request("manage_words", cx);
            }
            "retry_review" => {
                self.open_tool("review");
                self.request("retry_review", cx);
            }
            "history" => {
                self.open_tool("history");
                self.list_history(0);
            }
            "review" if self.standalone => {
                self.open_tool("review");
                self.request("review", cx);
            }
            "review" => {
                self.go("service");
                if self.tools.review.source.is_empty() {
                    self.request("review", cx);
                } else {
                    self.open_tool("review");
                }
            }
            "quick_first" => self.request("quick_first", cx),
            "about" => self.request("about", cx),
            _ => self.go(page),
        }
    }

    pub(super) fn back(&mut self) {
        if self.tools.document_open() {
            self.open_tool("about");
            return;
        }
        self.refocus = true;
        self.tools.page = None;
        self.notice = None;
    }

    pub(super) fn open_tool(&mut self, action: &'static str) {
        let title = match action {
            "quick" => "快速设置",
            "manage_words" => "个人词库",
            "review" => "整理文字",
            "history" => "听写历史",
            "license" => "MIT 许可证",
            "third_party" => "第三方组件",
            _ => "关于鲸尾",
        };
        if self.tools.page.map(|p| p.0) != Some(action) {
            self.refocus = true;
            self.tool_scroll = ScrollHandle::new();
        }
        self.tools.page = Some((action, title));
        self.notice = None;
    }

    pub(super) fn tool_request(&mut self, action: &'static str, values: Value) {
        if self.pending.is_some() || self.tools.question.is_some() {
            return;
        }
        self.stop_probe();
        if send(action, values).is_err() {
            self.notice = Some(("连接已断开，请重新打开设置。".into(), true));
        } else {
            self.pending = Some(action);
            self.notice = None;
        }
    }

    pub(super) fn answer(&mut self, choice: &'static str) {
        let Some(q) = self.tools.question.take() else {
            return;
        };
        self.refocus = true;
        self.tool_request(choice, json!({}));
        if self.pending.is_some() && choice != "dismiss" {
            self.pending = Some(q.action);
        }
    }

    pub(super) fn confirmation(&self, q: &Question, cx: &mut Context<Self>) -> Div {
        let mut actions = div().flex().justify_end().gap(px(12.)).child(
            self.tool_button("cancel-action", "取消", cx, |s, _| s.answer("dismiss"))
                .track_focus(&q.cancel)
                .focus(|s| s.border_color(rgb(ACCENT)).bg(rgb(TINT))),
        );
        if q.merge {
            actions = actions.child(self.tool_button("switch", "只切换位置", cx, |s, _| {
                s.answer("switch_only")
            }));
        }
        let color = if q.merge { ACCENT } else { 0xac422e };
        div()
            .size_full()
            .p(px(42.))
            .flex()
            .items_center()
            .justify_center()
            .child(
                panel()
                    .w_full()
                    .max_w(px(586.))
                    .max_h_full()
                    .py(px(22.))
                    .gap(px(20.))
                    .child(
                        div()
                            .font_weight(FontWeight::BOLD)
                            .text_size(px(20.))
                            .child("请确认操作"),
                    )
                    .child(div().id("question").min_h_0().overflow_y_scroll().children(
                        q.message.lines().map(|line| {
                            if std::path::Path::new(line).is_absolute() {
                                path_text(line)
                                    .text_size(px(13.))
                                    .text_color(rgb(MUTED))
                                    .py(px(4.))
                            } else {
                                div().child(line.to_owned())
                            }
                        }),
                    ))
                    .child(
                        actions.child(
                            self.tool_button("accept-action", q.label.clone(), cx, |s, _| {
                                s.answer("accept")
                            })
                            .bg(rgb(color))
                            .text_color(rgb(WHITE)),
                        ),
                    ),
            )
    }

    pub(super) fn browse(&mut self, action: &'static str, cx: &mut Context<Self>) {
        let files = action == "words_import";
        let picker = cx.prompt_for_paths(PathPromptOptions {
            files,
            directories: !files,
            multiple: false,
            prompt: Some(
                if files {
                    "选择文本词库（.txt 或 .tsv）"
                } else {
                    "选择模型目录"
                }
                .into(),
            ),
        });
        self.pending = Some(action);
        cx.spawn(async move |this, cx| {
            let result = picker.await;
            let _ = this.update(cx, |s, cx| {
                s.pending = None;
                s.notice = None;
                match result {
                    Ok(Ok(Some(paths))) if !paths.is_empty() => {
                        let path = paths[0].to_string_lossy().into_owned();
                        if files {
                            s.tool_request(action, json!({"file":path}));
                        } else {
                            let key = if action == "browse_profile" {
                                "profile_folder"
                            } else {
                                "model_dir"
                            };
                            s.inputs.remove(key);
                            *s.draft.text(key) = path;
                        }
                    }
                    Ok(Ok(_)) => (),
                    _ => s.notice = Some(("无法打开文件选择器。".into(), true)),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(super) fn tool_response(&mut self, action: &'static str, patch: &mut protocol::Patch) {
        if let Some(words) = patch.words.take() {
            self.tools.words = words;
            if matches!(
                action,
                "manage_words" | "words_add" | "words_edit" | "words_clear"
            ) {
                self.tools.input = None;
                self.tools.editing = None;
            }
            self.open_tool("manage_words");
        }
        if let Some(review) = patch.review.take() {
            if matches!(action, "review" | "history" | "retry_review") {
                self.tools.result.clear();
                self.tools.preview = None;
            }
            self.tools.review = review;
            self.open_tool("review");
        }
        if let Some(result) = patch.review_result.take() {
            self.tools.result = result;
            self.tools.preview = None;
        }
        if let Some(text) = patch.document.take() {
            self.tools.document = text;
            self.open_tool(action);
        }
        if action == "clear_records" {
            self.tools.review = Default::default();
            self.tools.result.clear();
            self.tools.preview = None;
        } else if matches!(action, "clear_keys" | "reset_settings") {
            self.tools = Tools::default();
        } else if action == "apply" {
            self.tools.review.enabled = false;
            self.tools.review.route = "设置已应用，请先复制需要保留的预览，再载入最新一段。".into();
        }
    }

    fn tool_button(
        &self,
        id: impl Into<SharedString>,
        label: impl Into<SharedString>,
        cx: &mut Context<Self>,
        click: impl Fn(&mut Self, &mut Context<Self>) + 'static,
    ) -> Stateful<Div> {
        self.button(id, cx, click)
            .px(px(11.))
            .h(px(34.))
            .text_size(px(14.))
            .text_color(rgb(ACCENT))
            .bg(rgb(WHITE))
            .border_color(rgb(LINE))
            .hover(|el| el.border_color(rgb(ACCENT)).opacity(0.85))
            .child(label.into())
    }

    fn save_word(&mut self, cx: &mut Context<Self>) {
        let Some(input) = &self.tools.input else {
            return;
        };
        let word = input.read(cx).value().to_string();
        let row = self.tools.editing;
        self.tool_request(
            if row.is_some() {
                "words_edit"
            } else {
                "words_add"
            },
            json!({"word":word,"row":row}),
        );
    }

    pub(super) fn word_page(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let edit = self.tools.editing;
        let book = &self.tools.words;
        let input = self.tools.input.get_or_insert_with(|| {
            let value = edit
                .and_then(|i| book.rows.get(i))
                .cloned()
                .unwrap_or_default();
            let input = cx.new(|cx| {
                InputState::new(window, cx)
                    .default_value(value)
                    .placeholder("输入词条，按回车确认")
            });
            cx.subscribe(&input, |s, entity, event: &InputEvent, cx| {
                if s.tools.input.as_ref() == Some(&entity)
                    && matches!(event, InputEvent::PressEnter { .. })
                {
                    s.save_word(cx);
                    cx.notify();
                }
            })
            .detach();
            input
        });
        let word_input = Input::new(input).disabled(self.pending.is_some());
        let mut entry = div()
            .flex()
            .items_center()
            .gap(px(8.))
            .child(self.focus_row().flex_1().min_w_0().child(word_input))
            .child(
                self.tool_button(
                    "submit-word",
                    if edit.is_some() {
                        "确认修改"
                    } else {
                        "添加"
                    },
                    cx,
                    Self::save_word,
                )
                .bg(rgb(ACCENT))
                .text_color(rgb(WHITE)),
            );
        if edit.is_some() {
            entry = entry.child(self.tool_button("stop-edit", "取消编辑", cx, |s, _| {
                s.tools.editing = None;
                s.tools.input = None;
                s.notice = None;
            }));
        }
        let mut bar = div()
            .flex()
            .flex_wrap()
            .items_center()
            .py(px(12.))
            .gap(px(8.))
            .child(
                hint(format!(
                    "共 {} 条 · 第 {} / {} 页",
                    book.total,
                    book.page + 1,
                    book.pages
                ))
                .flex_1(),
            );
        if edit.is_none() {
            if book.page > 0 {
                bar = bar.child(self.command("words_prev", "上一页", cx));
            }
            if book.page + 1 < book.pages {
                bar = bar.child(self.command("words_next", "下一页", cx));
            }
            bar = bar.child(self.command("words_import", "导入文本", cx));
            if book.total > 0 {
                bar = bar.child(
                    self.command("words_clear", "清空", cx)
                        .text_color(rgb(0xb33922)),
                );
            }
        }
        let mut list = panel().child(bar);
        if book.rows.is_empty() {
            list = list
                .child(divider())
                .child(hint("词库还是空的。可以逐条添加，或导入 .txt 和 .tsv 文本。").py(px(22.)));
        }
        for (i, word) in book.rows.iter().enumerate() {
            let mut line = div()
                .flex()
                .items_center()
                .py(px(8.))
                .gap(px(8.))
                .child(div().flex_1().min_w_0().child(word.clone()));
            if edit.is_none() {
                line = line
                    .child(
                        self.tool_button(format!("edit-{i}"), "编辑", cx, move |s, _| {
                            s.tools.editing = Some(i);
                            s.tools.input = None;
                            s.notice = None;
                        }),
                    )
                    .child(
                        self.tool_button(format!("delete-{i}"), "删除", cx, move |s, _| {
                            s.tool_request("words_delete", json!({"row":i}));
                        })
                        .text_color(rgb(0xb33922)),
                    );
            }
            list = list.child(divider()).child(line);
        }
        div()
            .child(
                section("当前词库 · 修改立即生效，取消设置不会撤销")
                    .child(hint(book.path.clone()))
                    .child(entry)
                    .child(hint(
                        "普通词如 Cetoura　·　指定读音如 Luna|lu na　·　替换规则如 错写=>正写",
                    )),
            )
            .child(list)
    }

    pub(super) fn review_page(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let r = &self.tools.review;
        let preview = self.tools.preview.get_or_insert_with(|| {
            cx.new(|cx| {
                TextareaState::new(window, cx)
                    .rows(6)
                    .default_value(self.tools.result.clone())
                    .placeholder("生成后可在这里修改文字")
            })
        });
        let area = Textarea::new(preview).disabled(self.pending.is_some());
        let mut tasks = div().flex().flex_wrap().gap(px(6.));
        let smart = [("smart", "智能整理")];
        for (task, label) in smart.iter().filter(|_| r.smart).chain(TASKS) {
            let task = *task;
            tasks = tasks.child(
                self.tool_button(task, *label, cx, move |s, _| {
                    s.tool_request("review_task", json!({"task":task}))
                })
                .when(task == r.task, |el| {
                    el.bg(rgb(TINT)).border_color(rgb(ACCENT))
                }),
            );
        }
        let mut bar = div()
            .flex()
            .flex_wrap()
            .gap(px(8.))
            .child(self.tool_button("copy-source", "复制原文", cx, |s, _| {
                s.tool_request("copy_preview", json!({"text":s.tools.review.source}));
            }))
            .child(self.command("review", "载入最新一段", cx))
            .child(self.command("edit_rules", "调整整理规则", cx))
            .child(self.command("refresh_rules", "更新规则", cx));
        if r.enabled {
            bar = bar.child(
                self.tool_button("generate", "生成预览", cx, |s, cx| {
                    s.request("generate", cx)
                })
                .bg(rgb(ACCENT))
                .text_color(rgb(WHITE)),
            );
        }
        div()
            .child(section("听写原文").child(panel().py(px(14.)).child(r.source.clone())))
            .child(
                section("本次整理 · 使用已应用的设置")
                    .child(tasks)
                    .child(hint(r.route.clone()))
                    .child(bar)
                    .child(hint(
                        "载入会清空预览，生成会覆盖预览。两者都不会修改原输入框。",
                    )),
            )
            .child(
                section("整理预览 · 可编辑")
                    .child(self.focus_row().child(area))
                    .child(div().flex().justify_end().child(self.tool_button(
                        "copy-preview",
                        "复制预览",
                        cx,
                        |s, cx| {
                            if let Some(preview) = &s.tools.preview {
                                let text = preview.read(cx).value().to_string();
                                if !text.is_empty() {
                                    s.tool_request("copy_preview", json!({"text":text}));
                                }
                            }
                        },
                    ))),
            )
    }
}
