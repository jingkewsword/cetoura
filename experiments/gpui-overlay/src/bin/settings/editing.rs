use super::*;
use gpui::AnimationExt;

const MODES: &[(&str, &str)] = &[
    ("raw", "原文"),
    ("local", "自然听写"),
    ("preview", "智能整理"),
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
                    let d = &mut s.draft;
                    d.pauses = true;
                    d.context = true;
                    d.repeats = true;
                    d.normalize_numbers = true;
                    d.normalize_cjk_spaces = true;
                    d.trim_period = false;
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
        let task = self.draft.smart.task.as_str();
        let mut modules = panel()
            .child(self.switch(
                "保留本人口吻",
                "沿用第一人称、习惯用词和句尾语气。",
                |s| &mut s.smart.voice,
                cx,
            ))
            .child(divider())
            .child(self.switch(
                "强调保护数字与专名",
                "提示模型保留原样。提取要点时额外核对数字和英文。",
                |s| &mut s.smart.protect,
                cx,
            ));
        if task == "format" {
            modules =
                modules.child(hint("只分段仅允许换行，清理犹豫和处理改口已暂停。").mb(px(12.)));
        } else {
            modules = modules
                .child(divider())
                .child(self.switch(
                    "清理犹豫和口吃",
                    "保留独立答复和有意重复。",
                    |s| &mut s.smart.fillers,
                    cx,
                ))
                .child(divider())
                .child(self.switch(
                    "处理明确改口",
                    "轻清理和严格分条只处理明确撤回的日期。要点模式允许模型判断。",
                    |s| &mut s.smart.corrections,
                    cx,
                ));
        }
        let prompt = self.instructions(true, window, cx);
        let mut body = section("提示词模块")
            .child(modules)
            .child(
                panel()
                    .py(px(14.))
                    .gap(px(10.))
                    .child("附加偏好（可选，最多 800 字）")
                    .child(prompt)
                    .child(hint(
                        "附加偏好会随文字发给所选模型。分段和分条仍须通过原文校验。",
                    ))
                    .child(
                        div()
                            .flex()
                            .flex_wrap()
                            .gap(px(8.))
                            .child(self.command("smart_prompt", "查看完整提示词与示例", cx))
                            .child(self.edit_action("smart-defaults", "恢复默认", cx, |s| {
                                s.draft.use_smart(Default::default());
                                s.smart_prompt = None;
                            })),
                    )
                    .when(
                        self.preview_action == "smart_prompt" && !self.preview.is_empty(),
                        |s| s.child(hint(self.preview.clone()).p(px(10.)).bg(rgb(WHITE))),
                    ),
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
        if self.draft.cleanup == "api" && self.draft.smart.task != "format" {
            body = body.child(panel().child(self.format_options(cx)));
        }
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
        let mut route = panel()
            .py(px(14.))
            .gap(px(10.))
            .child("整理任务")
            .child(self.choices("smart-task", |s| &mut s.smart.task, SMART_TASKS, cx));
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
        }).child(divider()).child(row("整理服务",where_to,self.link("service","模型与超时",cx)))
    }

    pub(super) fn cleanup(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let smart = d.smart_mode();
        let info = match d.cleanup.as_str() {
            "raw" => "直接使用识别原文，跳过数字、词库和整理。识别引擎自身仍可能调整文字。",
            "local" => "推荐日常使用。用本机规则整理文字，保留原有语气，不调用文字模型。",
            "off" => "沿用旧版的词库与格式设置，未开启清理。选择「原文」可跳过这些处理。",
            _ => "按任务组合提示词，可使用本机或在线文字模型。",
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
                .child(self.smart_route(cx))
                .child(self.smart_options(window, cx));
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
                            self.link("service", "配置服务", cx),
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
