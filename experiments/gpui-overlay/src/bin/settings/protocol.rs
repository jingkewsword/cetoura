use serde::{Deserialize, Serialize};
use std::io::{self, BufRead, Write};

// Keep a whitelist: never reflect unknown data from the host back into a request.
#[derive(Clone, Debug, Deserialize, Serialize, PartialEq)]
pub struct Settings {
    pub hotkey: String,
    pub mode: String,
    pub paste: bool,
    pub backend: String,
    pub profile: String,
    pub remote: bool,
    pub status: String,
    pub cleanup: String,
    pub pauses: bool,
    pub repeats: bool,
    #[serde(default)]
    pub trim_period: bool,
    pub provider: String,
    pub llm_task: String,
    pub llm_enabled: bool,
    pub normalize_numbers: bool,
    pub normalize_cjk_spaces: bool,
    pub overlay_enabled: bool,
    pub partial_enabled: bool,
    pub stream_preview: bool,
    pub dict_location: String,
}

impl Settings {
    pub fn valid_cleanup(&self) -> bool {
        self.cleanup != "local" || self.pauses || self.repeats
    }
}

#[derive(Serialize, Clone, Copy, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Action {
    Save,
    Apply,
    Advanced,
}

#[derive(Serialize)]
pub struct Request<'a> {
    pub action: Action,
    pub page: &'static str,
    pub settings: &'a Settings,
}

impl Request<'_> {
    pub fn send(&self, mut writer: impl Write) -> io::Result<()> {
        serde_json::to_writer(&mut writer, self)?;
        writer.write_all(b"\n")?;
        writer.flush()
    }
}

#[derive(Deserialize)]
pub struct Reply {
    pub ok: bool,
    pub message: String,
    pub settings: Option<Settings>,
}

pub fn connect() -> io::Result<(Settings, async_channel::Receiver<Reply>)> {
    let mut lines = io::stdin().lock().lines();
    let initial = lines.next().ok_or(io::ErrorKind::UnexpectedEof)??;
    let settings = serde_json::from_str(&initial)?;
    drop(lines);
    let (tx, rx) = async_channel::bounded(1);
    std::thread::spawn(move || {
        for line in io::stdin().lock().lines().map_while(Result::ok) {
            let reply = serde_json::from_str(&line).unwrap_or_else(|_| Reply {
                ok: false,
                message: "无法读取确认信息，请重新打开设置核对结果。".into(),
                settings: None,
            });
            if tx.send_blocking(reply).is_err() {
                break;
            }
        }
    });
    Ok((settings, rx))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Settings {
        serde_json::from_str(
            r#"{
            "hotkey":"left ctrl","mode":"hold","paste":false,"backend":"cpu",
            "profile":"中文\n方案","remote":false,"status":"就绪","cleanup":"off",
            "pauses":false,"repeats":false,"provider":"未选择","llm_task":"none",
            "llm_enabled":false,"normalize_numbers":true,"normalize_cjk_spaces":true,
            "overlay_enabled":true,"partial_enabled":true,"stream_preview":false,
            "dict_location":"portable","unknown":"discard"
        }"#,
        )
        .unwrap()
    }

    #[test]
    fn sends_single_line_with_only_known_fields() {
        let mut draft = sample();
        draft.paste = true;
        for (action, name) in [
            (Action::Apply, "apply"),
            (Action::Save, "save"),
            (Action::Advanced, "advanced"),
        ] {
            let mut out = vec![];
            Request {
                action,
                page: "engine",
                settings: &draft,
            }
            .send(&mut out)
            .unwrap();
            assert_eq!(out.iter().filter(|&&b| b == b'\n').count(), 1);
            assert_eq!(out.last(), Some(&b'\n'));
            let value: serde_json::Value = serde_json::from_slice(&out).unwrap();
            assert_eq!(value["action"], name);
            assert_eq!(value["page"], "engine");
            assert!(value["settings"].get("unknown").is_none());
            assert_eq!(
                serde_json::from_value::<Settings>(value["settings"].clone()).unwrap(),
                draft
            );
        }
    }

    #[test]
    fn only_local_cleanup_requires_an_option() {
        let mut s = sample();
        assert!(s.valid_cleanup());
        s.cleanup = "local".into();
        assert!(!s.valid_cleanup());
        s.repeats = true;
        assert!(s.valid_cleanup());
        s.repeats = false;
        s.cleanup = "api".into();
        assert!(s.valid_cleanup());
    }
}
