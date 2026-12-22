use super::*;
use gpui_kit::component::input::Input;
use serde_json::json;

#[derive(Default)]
pub(super) struct StatsView {
    pub detailed: bool,
    pub summary: Vec<String>,
    pub calls: Vec<String>,
    range: Option<[Entity<InputState>; 2]>,
}

impl Editor {
    pub(super) fn stats_panel(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let range = self
            .stats
            .range
            .get_or_insert_with(|| {
                ["开始 YYYY-MM-DD", "结束 YYYY-MM-DD"]
                    .map(|hint| cx.new(|cx| InputState::new(window, cx).placeholder(hint)))
            })
            .clone();
        let dates = div()
            .flex()
            .items_center()
            .gap(px(8.))
            .children(range.iter().map(|state| {
                div()
                    .flex_1()
                    .min_w_0()
                    .child(Input::new(state).disabled(self.pending.is_some()))
            }))
            .child(
                self.button("stats-range", cx, move |s, cx| {
                    let [start, end] = range
                        .each_ref()
                        .map(|field| field.read(cx).value().trim().to_owned());
                    s.tool_request(
                        "stats_report",
                        json!({"span":"custom","start":start,"end":end}),
                    );
                })
                .h(px(34.))
                .px(px(10.))
                .border_color(rgb(LINE))
                .text_color(rgb(ACCENT))
                .child("查询日期"),
            );
        let periods = div().flex().flex_wrap().gap(px(8.)).children(
            [
                ("today", "今日"),
                ("week", "本周"),
                ("month", "本月"),
                ("all", "累计"),
            ]
            .into_iter()
            .map(|(span, label)| {
                self.button(format!("stats-{span}"), cx, move |s, _| {
                    s.tool_request("stats_report", json!({"span":span}));
                })
                .h(px(34.))
                .px(px(14.))
                .border_color(rgb(LINE))
                .bg(rgb(WHITE))
                .text_color(rgb(ACCENT))
                .child(label)
            }),
        );
        let mut content = panel().pb(px(14.)).gap(px(10.))
            .child(self.switch("按日保存听写统计",
                "默认关闭。应用后仅在本机保存汇总，不含录音、文字、密钥或服务地址。关闭停止新增，历史保留至手动清空。",
                |d| &mut d.dictation_stats,cx))
            .child(divider())
            .child(hint(if self.saved.dictation_stats {"当前已开启 · 按本地日期统计，周一为每周首日。"} else {"当前已关闭 · 可查询已保存的统计。"}))
            .child(hint(self.saved.overview.join("    ")))
            .child(self.button("expand-stats",cx,|s,_|s.stats.detailed=!s.stats.detailed).text_color(rgb(ACCENT)).child(if self.stats.detailed{"收起明细"}else{"日期查询与模型明细"}));
        if !self.stats.detailed {
            return content;
        }
        content = content.child(periods).child(dates);
        if !self.stats.summary.is_empty() {
            content=content.child(divider()).child("正式听写")
                .children(self.stats.summary.iter().cloned().map(hint))
                .child(hint("成功含复制。语速按成功字符与对应录音时长计算，回退不重复计次。"))
                .child(divider()).child("在线识别调用")
                .children(self.stats.calls.iter().cloned().map(hint))
                .child(hint("仅含正式听写，取消或失败也可能产生费用。估算不含折扣、免费额度、未知用量和整理服务，实际费用以账单为准。"));
        }
        content.child(divider()).child(div().flex().flex_wrap().gap(px(10.))
            .child(self.button("stats-pricing",cx,|_,cx|cx.open_url("https://help.aliyun.com/zh/model-studio/model-pricing"))
                .text_color(rgb(ACCENT)).h(px(34.)).child("百炼标价 ↗"))
            .child(self.button("stats-bill",cx,|_,cx|cx.open_url("https://bailian.console.aliyun.com/cn-beijing/costing-balance/overview/detail"))
                .text_color(rgb(ACCENT)).h(px(34.)).child("账单明细 ↗"))
            .child(div().flex_1())
            .child(self.button("stats-clear",cx,|s,_|s.tool_request("stats_clear",json!({})))
                .text_color(rgb(0xb33922)).h(px(34.)).child("清空统计…")))
    }
}
