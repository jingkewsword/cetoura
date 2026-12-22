use super::*;
use gpui::AnimationExt;

const MODES: &[(&str, &str)] = &[
    ("raw", "原文"),
    ("local", "本地规则"),
    ("preview", "LLM 辅助"),
];
const SMART_TASKS: &[(&str, &str)] = &[
    ("polish", "轻清理"),
    ("format", "只分段"),
    ("strict", "严格分条"),
    ("points", "提取要点"),
];

impl Editor {
    fn edit_action(
        &self,
        id: impl Into<SharedString>,
        label: &'static str,
        cx: &mut Context<Self>,
        f: impl Fn(&mut Self) + 'static,
    ) -> Stateful<Div> {
        self.button(id, cx, move |s, _| {
            s.notice = None;
            s.preview.clear();
            f(s);
        })
        .px(px(10.))
        .h(px(32.))
        .text_size(px(14.))
        .border_color(rgb(LINE))
        .bg(rgb(WHITE))
        .text_color(rgb(ACCENT))
        .hover(|s| s.bg(rgb(TINT)))
        .child(label)
    }

    fn format_options(&self, cx: &mut Context<Self>) -> Div {
        div()
            .child(self.switch(
                "转换数字、单位和编号",
                "例如，版本一点二 → 版本1.2。",
                |s| &mut s.normalize_numbers,
                cx,
            ))
            .child(divider())
            .child(self.switch(
                "去掉整段末尾的句号",
                "保留问号和感叹号。",
                |s| &mut s.trim_period,
                cx,
            ))
            .child(divider())
            .child(self.switch(
                "去掉中文里多余的空格",
                "",
                |s| &mut s.normalize_cjk_spaces,
                cx,
            ))
    }

    fn natural(&self, cx: &mut Context<Self>) -> Div {
        panel()
            .child(self.switch(
                "清理句中停顿",
                "我觉得，嗯，应该 → 我觉得应该",
                |s| &mut s.pauses,
                cx,
            ))
            .when(self.draft.pauses, |s| {
                s.child(divider()).child(self.switch(
                    "结合上下文修复断句",
                    "只在本机分段处检查前后搭配。保留语气和转折。",
                    |s| &mut s.context,
                    cx,
                ))
            })
            .child(divider())
            .child(self.switch(
                "清理口吃和明显重复",
                "保留有意强调和引用内容。",
                |s| &mut s.repeats,
                cx,
            ))
            .when(!self.draft.valid_cleanup(), |s| {
                s.child(warning("请至少保留一项清理规则。"))
            })
            .child(divider())
            .child(self.format_options(cx))
            .child(
                self.edit_action("natural-defaults", "恢复推荐设置", cx, |s| {
                    s.draft.recommend_natural();
                })
                .mb(px(14.)),
            )
    }

    fn combinations(&self, cx: &mut Context<Self>) -> Div {
        let mut slots = div().flex().flex_col().gap(px(8.));
        for i in 0..3 {
            let item = self.draft.smart_slots.get(i).and_then(Option::as_ref);
            let task = item
                .and_then(|p| SMART_TASKS.iter().find(|(k, _)| *k == p.task))
                .map_or("未保存", |(_, label)| *label);
            let line = div()
                .flex()
                .items_center()
                .gap(px(8.))
                .child(hint(format!("组合 {}　{}", i + 1, task)).flex_1())
                .when_some(item.cloned(), |line, preset| {
                    line.child(self.edit_action(format!("load-{i}"), "使用", cx, move |s| {
                        s.draft.use_smart(preset.clone());
                        s.smart_prompt = None;
                    }))
                    .child(self.edit_action(
                        format!("clear-{i}"),
                        "清空",
                        cx,
                        move |s| s.draft.smart_slots[i] = None,
                    ))
                })
                .child(self.edit_action(
                    format!("save-{i}"),
                    if item.is_some() {
                        "覆盖组合"
                    } else {
                        "存入组合"
                    },
                    cx,
                    move |s| {
                        let d = &mut s.draft;
                        d.smart_slots.resize(3, None);
                        d.smart_slots[i] = Some(d.smart.clone());
                        s.notice = Some(("已存入草稿，点击应用或确定后生效。".into(), false));
                    },
                ));
            slots = slots.child(line);
        }
        slots
    }

    fn smart_options(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let task_name = self.draft.smart.task.clone();
        let task = task_name.as_str();
        let mut modules = div().flex().flex_wrap().gap(px(7.));
        for (id, label, active) in [
            ("voice", "保留口吻", self.draft.smart.voice),
            ("protect", "保护数字和专名", self.draft.smart.protect),
            ("fillers", "清理犹豫和口吃", self.draft.smart.fillers),
            ("corrections", "处理明确改口", self.draft.smart.corrections),
        ] {
            if task == "format" && matches!(id, "fillers" | "corrections") {
                continue;
            }
            modules = modules.child(
                self.edit_action(id, label, cx, move |s| {
                    let opts = &mut s.draft.smart;
                    let value = match id {
                        "voice" => &mut opts.voice,
                        "protect" => &mut opts.protect,
                        "fillers" => &mut opts.fillers,
                        _ => &mut opts.corrections,
                    };
                    *value = !*value;
                })
                .when(active, |el| el.bg(rgb(TINT)).border_color(rgb(ACCENT))),
            );
        }
        let prompt = self.instructions(true, window, cx);
        let body = panel()
            .py(px(12.))
            .gap(px(9.))
            .child(self.choices("smart-task", |s| &mut s.smart.task, SMART_TASKS, cx))
            .child(hint(
                "轻清理去停顿 · 只分段加换行 · 严格分条按原顺序编号 · 提取要点允许改写",
            ))
            .child(hint(match task {
                "format" => "仅调整段落，暂停删词与改口。",
                "strict" => "保留顺序和字词，校验后编号。",
                "points" => "可能遗漏细节，仅可手动预览。",
                _ => "保留原意，仅允许有限删除和明确日期改口。",
            }))
            .child(
                div()
                    .flex()
                    .flex_wrap()
                    .gap(px(9.))
                    .items_center()
                    .child("提示词模块")
                    .child(hint(
                        "蓝色为启用 · 保留语气，保护数字与专名，按需删口吃或修正改口",
                    )),
            )
            .child(modules)
            .child(
                panel()
                    .py(px(14.))
                    .gap(px(10.))
                    .child(
                        div()
                            .flex()
                            .flex_wrap()
                            .gap(px(8.))
                            .child(
                                self.command("smart_prompt", "完整提示词与示例", cx)
                                    .text_size(px(13.))
                                    .text_color(rgb(ACCENT)),
                            )
                            .child(self.edit_action("smart-defaults", "恢复默认", cx, |s| {
                                s.draft.use_smart(Default::default());
                                s.smart_prompt = None;
                            })),
                    )
                    .when(
                        self.preview_action == "smart_prompt" && !self.preview.is_empty(),
                        |s| s.child(hint(self.preview.clone()).p(px(10.)).bg(rgb(WHITE))),
                    )
                    .child("附加偏好（可选，最多 800 字）")
                    .child(prompt)
                    .child(hint(
                        "附加偏好会随文字发给所选模型。分段和分条仍须通过原文校验。",
                    )),
            )
            .child(
                panel()
                    .py(px(14.))
                    .gap(px(9.))
                    .child("我的组合")
                    .child(hint(
                        "保存任务、提示词模块和附加偏好。服务、密钥和触发方式不会跟随组合切换。",
                    ))
                    .child(self.combinations(cx)),
            );
        body
    }

    fn smart_route(&self, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let manual = d.cleanup == "preview";
        let where_to = match d.provider.as_str() {
            "local" => "本机模型".to_string(),
            "" | "auto" => "请明确选择本机或在线服务".to_string(),
            name => format!("在线服务 · {name}（可能计费）"),
        };
        let mut route = panel().py(px(14.)).gap(px(10.));
        if d.smart.task == "points" {
            route = route.child(hint("提取要点可能改写或遗漏信息，仅提供手动预览。"));
        } else {
            route = route.child(divider()).child("触发方式").child(self.choices(
                "trigger",
                |s| &mut s.cleanup,
                &[("preview", "手动预览"), ("api", "上屏前自动整理")],
                cx,
            ));
        }
        route.child(if manual {
            hint("日常听写直接上屏原文。应用后在托盘选择「整理上一段 → 智能整理」，点击生成预览才发送文字。")
        } else {
            warning("每次听写会把文字发给所选服务，返回结果直接上屏。超时或校验失败时保留输入文本。")
        }).child(divider()).child(row("整理服务",where_to,self.link("cleanup","模型与超时",cx)))
    }

    pub(super) fn cleanup(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let smart = d.smart_mode();
        let info = match d.cleanup.as_str() {
            "raw" => "直接使用识别原文，跳过数字、词库和整理。识别引擎自身仍可能调整文字。",
            "local" => "推荐日常使用。用本机规则整理文字，保留原有语气，不调用文字模型。",
            "off" => "沿用旧版的词库与格式设置，未开启清理。选择「原文」可跳过这些处理。",
            _ => "先按本地规则清理，再交给指定模型。只分段保持原文。",
        };
        let mode = panel()
            .py(px(15.))
            .gap(px(10.))
            .child(self.choices("tier", |s| &mut s.cleanup, MODES, cx))
            .child(hint(info));
        let mut rules = div().flex().flex_col().gap(px(10.));
        let mut id = "original";
        if smart {
            id = "smart";
            rules = rules
                .child(self.smart_options(window, cx))
                .child(self.smart_route(cx));
            if self.draft.smart.task != "format" {
                rules = rules.child(section("模型前的本地规则").child(self.natural(cx)));
            }
        } else if d.cleanup == "local" {
            id = "natural";
            rules = rules.child(self.natural(cx));
        } else if d.cleanup == "off" {
            id = "legacy";
            rules = rules.child(panel().child(self.format_options(cx)));
        }
        // Reserve the final height on the first frame so a mode change never
        // animates the scroll offset or pushes the pointer onto another control.
        let page = div().child(section("整理模式 · 当前方案").child(mode).child(
            rules.with_animation(
                id,
                gpui::Animation::new(Duration::from_millis(155)),
                |el, t| el.opacity(0.35 + 0.65 * t),
            ),
        ));
        let d = &self.draft;
        if !smart {
            return page;
        }
        page.child(
            section("托盘 · 其他手动整理任务（全局）")
                .child(
                    panel()
                        .child(row(
                            "模型服务",
                            match d.provider.as_str() {
                                "local" => "本机模型".to_owned(),
                                "auto" => "自动选择".to_owned(),
                                _ => d.provider.clone(),
                            },
                            self.link("cleanup", "配置服务", cx),
                        ))
                        .child(divider())
                        .child(self.switch(
                            "允许其他手动任务调用模型",
                            "分段、分条和提取要点会发送文字给所选服务，可能产生费用。",
                            |s| &mut s.llm_enabled,
                            cx,
                        ))
                        .child(divider())
                        .child(
                            div()
                                .py(px(14.))
                                .flex()
                                .flex_col()
                                .gap(px(10.))
                                .child("未启用智能整理时的默认档位")
                                .child(self.choices("task", |s| &mut s.llm_task, TASKS, cx)),
                        ),
                )
                .child(self.manual_prompt(window, cx)),
        )
    }
}
