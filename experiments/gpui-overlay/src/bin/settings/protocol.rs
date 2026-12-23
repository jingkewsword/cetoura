use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::io::{self, BufRead, Write};

pub const ASR_ENGINES: &[(&str, &str)] = &[
    ("qwen", "千问 3.1 Flash · 录完上传"),
    ("qwen_stream", "千问 3.1 Flash · 流式 · 可能更贵"),
    ("qwen_message", "千问 3.1 Flash Message · 流式 · 可能更贵"),
    ("funasr", "阿里云 FunASR · 流式 · 可能更贵"),
    ("openai", "OpenAI 兼容转写"),
    ("local", "本地模型"),
];

#[derive(Clone, Deserialize, Serialize, PartialEq)]
#[serde(default)]
pub struct Smart {
    pub task: String,
    pub voice: bool,
    pub fillers: bool,
    pub corrections: bool,
    pub protect: bool,
    pub custom: String,
}

impl Default for Smart {
    fn default() -> Self {
        Self {
            task: "polish".into(),
            voice: true,
            fillers: true,
            corrections: false,
            protect: true,
            custom: String::new(),
        }
    }
}

#[derive(Clone, Default, Deserialize, Serialize, PartialEq)]
#[serde(default)]
pub struct Profile {
    pub id: String,
    #[serde(skip_deserializing, skip_serializing_if = "String::is_empty")]
    pub copy_from: String,
    pub name: String,
    pub kind: String,
    pub folder: String,
    #[serde(default, skip_serializing)]
    pub folder_available: bool,
    pub region: String,
    pub workspace: String,
    pub url: String,
    pub model: String,
    #[serde(skip_deserializing)]
    pub key: String,
    pub has_key: bool,
    pub fallback: bool,
    pub keep_dialect: bool,
    pub live_language: String,
    pub live_silence: String,
    pub near_field: bool,
    pub disfluency_removal_enabled: bool,
    pub intermediate_result_enabled: bool,
    pub online_hotwords_enabled: bool,
    pub online_hotwords: String,
    pub qwen_hotwords: String,
    pub provider: String,
    pub llm_model: String,
    #[serde(skip)]
    pub model_drafts: HashMap<String, String>,
    pub llm_local_model: String,
    pub llm_qwen_model: String,
    pub cleanup: String,
    pub pauses: bool,
    pub repeats: bool,
    pub context: bool,
    pub smart: Smart,
    pub trim_period: bool,
    pub normalize_numbers: bool,
    pub normalize_cjk_spaces: bool,
}

impl Profile {
    pub fn label(&self) -> &'static str {
        ASR_ENGINES
            .iter()
            .find(|(kind, _)| *kind == self.kind)
            .map_or("请选择识别引擎", |(_, label)| *label)
    }

    pub fn streaming(&self) -> bool {
        matches!(self.kind.as_str(), "qwen_stream" | "qwen_message" | "funasr")
    }

    pub fn bailian(&self) -> bool {
        self.kind == "qwen" || self.streaming()
    }

    pub fn supports_dialect(&self) -> bool {
        self.kind == "qwen" || self.qwen_live()
    }

    pub fn qwen_live(&self) -> bool {
        matches!(self.kind.as_str(), "qwen_stream" | "qwen_message")
    }

    pub fn forget_key(&mut self) {
        self.key.clear();
        self.has_key = false;
        self.copy_from.clear();
    }
}

// Keep a whitelist: never reflect unknown data from the host back into a request.
#[derive(Clone, Default, Deserialize, Serialize, PartialEq)]
pub struct Settings {
    #[serde(default)]
    pub smart: Smart,
    #[serde(default)]
    pub smart_slots: Vec<Option<Smart>>,
    #[serde(default)]
    pub context: bool,
    pub hotkey: String,
    pub mode: String,
    pub paste: bool,
    #[serde(default = "default_copy_on_failure")]
    pub copy_on_failure: bool,
    #[serde(default = "default_delivery_mode")]
    pub delivery_mode: String,
    pub backend: String,
    #[serde(default)]
    pub cuda_standby: bool,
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

    #[serde(default)]
    pub initial_page: String,
    pub asr_active: String,
    pub asr_profiles: Vec<Profile>,
    pub llm_model: String,
    pub llm_local_url: String,
    pub llm_local_model: String,
    pub llm_qwen_model: String,
    pub llm_workspace: String,
    pub llm_region: String,
    #[serde(skip_deserializing)]
    pub llm_key: String,
    #[serde(skip_deserializing, skip_serializing_if = "HashMap::is_empty")]
    pub service_keys: HashMap<String, String>,
    #[serde(default, skip_serializing)]
    pub configured_services: Vec<String>,
    pub llm_prompt_custom: String,
    pub llm_timeout: i32,
    pub llm_has_key: bool,
    #[serde(default, skip_serializing)]
    pub dsh_models: bool,
    #[serde(default, skip_serializing)]
    pub dsh_credentials: bool,
    #[serde(default, skip_serializing)]
    pub dsh_model_path: String,
    #[serde(default, skip_serializing)]
    pub dsh_key_path: String,
    #[serde(default, skip_serializing)]
    pub download_path: String,
    pub model_dir: String,
    #[serde(default, skip_serializing)]
    pub local_available: bool,
    pub language: String,
    pub qwen_hotwords: String,
    pub admin_status: String,
    pub dict_portable_path: String,
    pub dict_user_path: String,
    pub archive_status: String,
    #[serde(default, skip_serializing)]
    pub archive_path: String,
    #[serde(default, skip_serializing)]
    pub archive_shared: bool,
    pub version: String,
    pub devices: Vec<String>,
    pub device: i32,
    pub max_seconds: i32,
    pub num_threads: i32,
    pub debug_keep: i32,
    #[serde(default = "default_capacity")]
    pub history_mb: i32,
    #[serde(default = "default_copy_on_failure")]
    pub runtime_log: bool,
    #[serde(default)]
    pub login_start: bool,
    #[serde(default, skip_serializing)]
    pub login_available: bool,
    #[serde(default, skip_serializing)]
    pub login_note: String,
    #[serde(default = "default_copy_on_failure")]
    pub preload_local: bool,
    #[serde(default, skip_serializing)]
    pub overview: Vec<String>,
    pub portable_available: bool,
    pub homophones: bool,
    pub save_audio: bool,
    pub save_transcript: bool,
    #[serde(default)]
    pub log_timing: bool,
    #[serde(default)]
    pub dictation_stats: bool,
    #[serde(default, skip_serializing)]
    pub timing_path: String,
    #[serde(default, skip_serializing)]
    pub log_path: String,
    #[serde(default, skip_serializing)]
    pub env_path: String,
    #[serde(default, skip_serializing)]
    pub config_path: String,
    pub stream_available: bool,
}

fn default_capacity() -> i32 {
    4096
}

fn default_copy_on_failure() -> bool {
    true
}

fn default_delivery_mode() -> String {
    "smart".into()
}

impl Settings {
    pub fn recommend_natural(&mut self) {
        self.cleanup = "local".into();
        self.pauses = true;
        self.context = true;
        self.repeats = true;
        self.normalize_numbers = true;
        self.normalize_cjk_spaces = true;
        self.trim_period = false;
    }

    pub fn use_smart(&mut self, smart: Smart) {
        self.smart = smart;
        if self.smart.task == "points" {
            self.cleanup = "preview".into();
        }
    }

    pub fn smart_mode(&self) -> bool {
        matches!(self.cleanup.as_str(), "preview" | "api")
    }

    // A key may follow the same profile between Bailian models at the same address.
    // Return whether the editor also needs to discard its masked input.
    pub fn change_engine(&mut self, kind: &str) -> bool {
        let profile = self.active_mut();
        if profile.kind == kind {
            return false;
        }
        let was_bailian = profile.bailian();
        profile.kind = kind.into();
        profile.online_hotwords_enabled = false;
        profile.disfluency_removal_enabled = false;
        profile.intermediate_result_enabled = false;
        let forget_key = !was_bailian || !profile.bailian();
        if forget_key {
            profile.forget_key();
        }
        if !profile.supports_dialect() {
            profile.keep_dialect = false;
        }
        self.remote = kind != "local";
        forget_key
    }

    pub fn valid_cleanup(&self) -> bool {
        self.cleanup != "local" || self.pauses || self.repeats
    }

    pub fn active(&self) -> &Profile {
        self.asr_profiles
            .iter()
            .find(|p| p.id == self.asr_active)
            .expect("validated profile")
    }

    pub fn active_mut(&mut self) -> &mut Profile {
        self.asr_profiles
            .iter_mut()
            .find(|p| p.id == self.asr_active)
            .expect("validated profile")
    }

    pub fn validate(&self) -> bool {
        self.asr_profiles.iter().any(|p| p.id == "local")
            && self.asr_profiles.iter().any(|p| p.id == self.asr_active)
    }

    pub fn sync_cleanup(&mut self) {
        let Self {
            asr_profiles,
            asr_active,
            cleanup,
            pauses,
            repeats,
            ..
        } = self;
        if let Some(p) = asr_profiles.iter_mut().find(|p| p.id == *asr_active) {
            p.cleanup.clone_from(cleanup);
            p.pauses = *pauses;
            p.repeats = *repeats;
            p.context = self.context;
            p.smart.clone_from(&self.smart);
            p.trim_period = self.trim_period;
            p.normalize_numbers = self.normalize_numbers;
            p.normalize_cjk_spaces = self.normalize_cjk_spaces;
            p.qwen_hotwords.clone_from(&self.qwen_hotwords);
            p.provider.clone_from(&self.provider);
            p.llm_model.clone_from(&self.llm_model);
            p.llm_local_model.clone_from(&self.llm_local_model);
            p.llm_qwen_model.clone_from(&self.llm_qwen_model);
        }
    }

    // Only the service owns a typed key. Profile rows contain model choices, never service secrets.
    fn switch_service(&mut self, provider: &str) {
        if provider == self.provider {
            return;
        }
        if !self.llm_key.is_empty() {
            self.service_keys
                .insert(self.provider.clone(), std::mem::take(&mut self.llm_key));
        }
        self.llm_key = self.service_keys.remove(provider).unwrap_or_default();
        self.llm_has_key = self.configured_services.iter().any(|name| name == provider);
        self.provider = provider.into();
    }

    pub fn select_provider(&mut self, provider: &str) {
        if self.provider == provider {
            return;
        }
        let previous = self.provider.clone();
        let model = std::mem::take(&mut self.llm_model);
        let models = &mut self.active_mut().model_drafts;
        models.insert(previous, model);
        self.llm_model = models.remove(provider).unwrap_or_default();
        self.switch_service(provider);
    }

    pub fn select(&mut self, id: &str) {
        self.sync_cleanup();
        if let Some(i) = self.asr_profiles.iter().position(|p| p.id == id) {
            self.switch_service(&self.asr_profiles[i].provider.clone());
            let p = &self.asr_profiles[i];
            self.asr_active.clone_from(&p.id);
            self.profile.clone_from(&p.name);
            self.remote = p.kind != "local";
            self.cleanup.clone_from(&p.cleanup);
            self.pauses = p.pauses;
            self.repeats = p.repeats;
            self.context = p.context;
            self.smart.clone_from(&p.smart);
            self.trim_period = p.trim_period;
            self.normalize_numbers = p.normalize_numbers;
            self.normalize_cjk_spaces = p.normalize_cjk_spaces;
            self.qwen_hotwords.clone_from(&p.qwen_hotwords);
            self.llm_model.clone_from(&p.llm_model);
            self.llm_local_model.clone_from(&p.llm_local_model);
            self.llm_qwen_model.clone_from(&p.llm_qwen_model);
        }
    }

    pub fn copy_active(&mut self, id: String, name: String) {
        self.sync_cleanup();
        let mut copy = self.active().clone();
        if copy.has_key && copy.copy_from.is_empty() {
            copy.copy_from.clone_from(&copy.id);
        }
        copy.key.clear();
        copy.id = id;
        copy.name = name;
        self.asr_profiles.push(copy);
    }

    pub fn number(&mut self, key: &str) -> Option<(&mut i32, i32, i32, &'static str)> {
        Some(match key {
            "llm_timeout" => (&mut self.llm_timeout, 3, 30, "服务超时"),
            "max_seconds" => (&mut self.max_seconds, 5, 600, "录音时长"),
            "num_threads" => (&mut self.num_threads, 1, 16, "CPU 线程"),
            "history_mb" => (&mut self.history_mb, 16, 102400, "容量"),
            "debug_keep" => (&mut self.debug_keep, 10, 50000, "保留条数"),
            _ => return None,
        })
    }

    pub fn text(&mut self, key: &str) -> &mut String {
        match key {
            "hotkey" => &mut self.hotkey,
            "model_dir" => &mut self.model_dir,
            "qwen_hotwords" => &mut self.qwen_hotwords,
            "profile_name" => &mut self.active_mut().name,
            "profile_folder" => &mut self.active_mut().folder,
            "profile_workspace" => &mut self.active_mut().workspace,
            "profile_url" => &mut self.active_mut().url,
            "profile_model" => &mut self.active_mut().model,
            "profile_hotwords" => &mut self.active_mut().online_hotwords,
            "profile_key" => &mut self.active_mut().key,
            "llm_model" => &mut self.llm_model,
            "llm_local_url" => &mut self.llm_local_url,
            "llm_local_model" => &mut self.llm_local_model,
            "llm_qwen_model" => &mut self.llm_qwen_model,
            "llm_workspace" => &mut self.llm_workspace,
            "llm_key" => &mut self.llm_key,
            _ => unreachable!("Unknown text field"),
        }
    }
}

#[derive(Default, Deserialize)]
#[serde(default)]
pub struct Patch {
    pub deleted: bool,
    pub history: Option<Vec<serde_json::Value>>,
    pub history_total: usize,
    pub history_page: usize,
    pub history_text: Option<String>,
    pub inventory: Option<Vec<serde_json::Value>>,
    pub levels: Option<Vec<i32>>,
    pub bands: Vec<i32>,
    pub indices: Vec<usize>,
    pub overview: Option<Vec<String>>,
    pub imported_words: Option<String>,
    pub words: Option<WordPage>,
    pub review: Option<Review>,
    pub review_result: Option<String>,
    pub document: Option<String>,
    pub hotkey: Option<String>,
    pub stats_summary: Option<Vec<String>>,
    pub stats_calls: Option<Vec<String>>,
    pub trial_status: Option<String>,
    pub trial_text: Option<String>,
    pub model_dir: Option<String>,
    pub archive_status: Option<String>,
    pub status: Option<String>,
    pub profile_folder: Option<String>,
    pub prompt_preview: Option<String>,
}

#[derive(Default, Deserialize)]
pub struct WordPage {
    pub path: String,
    pub total: usize,
    pub page: usize,
    pub pages: usize,
    pub rows: Vec<String>,
}

#[derive(Default, Deserialize)]
pub struct Review {
    #[serde(default)]
    pub smart: bool,
    pub source: String,
    pub task: String,
    pub route: String,
    pub enabled: bool,
}

#[derive(Serialize)]
pub struct Request<'a> {
    pub protocol: u8,
    pub action: &'static str,
    pub page: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub probe_id: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub settings: Option<&'a Settings>,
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
    pub navigate: Option<String>,
    pub question: Option<String>,
    #[serde(default)]
    pub merge: bool,
    pub probe_id: Option<u64>,
    #[serde(default)]
    pub confirm: bool,
    #[serde(default)]
    pub progress: bool,
    #[serde(default)]
    pub ok: bool,
    pub message: String,
    pub settings: Option<Settings>,
    #[serde(default)]
    pub patch: Patch,
}

pub fn connect() -> io::Result<(Settings, async_channel::Receiver<Reply>)> {
    let mut lines = io::stdin().lock().lines();
    let initial = lines.next().ok_or(io::ErrorKind::UnexpectedEof)??;
    let settings: Settings = serde_json::from_str(&initial)?;
    if !settings.validate() {
        return Err(io::ErrorKind::InvalidData.into());
    }
    drop(lines);
    let (tx, rx) = async_channel::bounded(1);
    std::thread::spawn(move || {
        for line in io::stdin().lock().lines().map_while(Result::ok) {
            let reply = serde_json::from_str(&line).unwrap_or_else(|_| Reply {
                navigate: None,
                question: None,
                merge: false,
                probe_id: None,
                confirm: false,
                progress: false,
                ok: false,
                message: "无法读取确认信息，请重新打开设置核对结果。".into(),
                settings: None,
                patch: Patch::default(),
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
        Settings {
            profile: "中文\n方案".into(),
            asr_active: "local".into(),
            asr_profiles: vec![
                Profile {
                    id: "local".into(),
                    name: "中文\n方案".into(),
                    kind: "local".into(),
                    ..Default::default()
                },
                Profile {
                    id: "test".into(),
                    name: "测试".into(),
                    kind: "qwen".into(),
                    cleanup: "api".into(),
                    ..Default::default()
                },
            ],
            cleanup: "off".into(),
            ..Default::default()
        }
    }

    #[test]
    fn failure_copy_defaults_on_and_preserves_opt_out() {
        let mut wire = serde_json::to_value(sample()).unwrap();
        wire.as_object_mut().unwrap().remove("copy_on_failure");
        let mut s: Settings = serde_json::from_value(wire).unwrap();
        assert!(s.copy_on_failure);
        s.copy_on_failure = false;
        s.select("test");
        assert_eq!(serde_json::to_value(s).unwrap()["copy_on_failure"], false);
    }

    #[test]
    fn cuda_standby_defaults_off_and_survives_profile_changes() {
        let mut wire = serde_json::to_value(sample()).unwrap();
        wire.as_object_mut().unwrap().remove("cuda_standby");
        let mut s: Settings = serde_json::from_value(wire).unwrap();
        assert!(!s.cuda_standby);
        s.cuda_standby = true;
        s.select("test");
        assert_eq!(serde_json::to_value(s).unwrap()["cuda_standby"], true);
    }

    #[test]
    fn timing_opt_in_is_independent_and_local_path_is_read_only() {
        let mut wire = serde_json::to_value(sample()).unwrap();
        wire.as_object_mut().unwrap().remove("log_timing");
        wire["timing_path"] = "test/path".into();
        let mut draft: Settings = serde_json::from_value(wire).unwrap();
        assert!(!draft.log_timing);
        draft.log_timing = true;
        let saved = serde_json::to_value(draft).unwrap();
        assert_eq!(saved["log_timing"], true);
        assert_eq!(saved["save_audio"], false);
        assert_eq!(saved["save_transcript"], false);
        for key in ["config_path", "log_path", "env_path"] {
            assert!(saved.get(key).is_none());
        }
        assert!(saved.get("timing_path").is_none());
    }

    #[test]
    fn online_terms_stay_with_their_profile_and_require_opt_in() {
        let mut s = sample();
        s.select("test");
        s.change_engine("qwen_stream");
        assert!(!s.active().online_hotwords_enabled);
        *s.text("profile_hotwords") = "云棉,澜霁".into();
        s.active_mut().online_hotwords_enabled = true;
        s.select("local");
        assert!(s.active().online_hotwords.is_empty() && s.qwen_hotwords.is_empty());
        s.select("test");
        let mut saved: Settings = serde_json::from_value(serde_json::to_value(s).unwrap()).unwrap();
        assert!(saved.active().online_hotwords_enabled);
        assert_eq!(saved.active().online_hotwords, "云棉,澜霁");
        saved.change_engine("funasr");
        saved.change_engine("qwen_stream");
        assert!(!saved.active().online_hotwords_enabled);
    }

    #[test]
    fn message_options_are_scoped_and_opt_in() {
        let mut s = sample();
        s.select("test");
        s.change_engine("qwen_message");
        let p = s.active_mut();
        assert!(!p.intermediate_result_enabled && !p.disfluency_removal_enabled);
        p.intermediate_result_enabled = true;
        p.disfluency_removal_enabled = true;
        p.live_silence = "1200".into();
        let restored: Profile = serde_json::from_value(serde_json::to_value(p).unwrap()).unwrap();
        assert!(restored.intermediate_result_enabled && restored.disfluency_removal_enabled);
        assert_eq!(restored.live_silence, "1200");
        s.change_engine("qwen_stream");
        assert!(!s.active().disfluency_removal_enabled && !s.active().intermediate_result_enabled);
    }

    #[test]
    fn streaming_engines_warn_about_cost_and_share_only_bailian_keys() {
        let mut s = sample();
        s.select("test");
        let p = s.active_mut();
        p.has_key = true;
        p.key = "typed".into();
        p.keep_dialect = true;
        p.region = "北京".into();
        p.fallback = true;
        for kind in ["qwen_stream", "qwen_message", "funasr"] {
            assert!(!s.change_engine(kind));
            let p = s.active();
            assert!(s.remote && p.streaming() && p.bailian());
            assert!(p.label().contains("流式") && p.label().contains("可能更贵"));
            assert!(p.has_key && p.key == "typed");
            assert!(p.region == "北京" && p.workspace.is_empty());
            assert!(p.fallback);
            assert_eq!(p.keep_dialect, kind != "funasr");
            let wire = serde_json::to_value(p).unwrap();
            assert_eq!(wire["kind"], kind);
        }
        assert!(!s.change_engine("qwen"));
        assert!(!s.active().streaming() && s.active().has_key);
        assert!(s.change_engine("openai"));
        assert!(!s.active().has_key && s.active().key.is_empty());
        s.active_mut().key = "other".into();
        assert!(!s.change_engine("openai"));
        assert_eq!(s.active().key, "other");
        assert!(s.change_engine("funasr"));
        assert!(s.active().key.is_empty());
        assert!(s.change_engine("local"));
        assert!(!s.remote);
    }

    #[test]
    fn profile_changes_keep_prompts_and_never_auto_summarize() {
        let mut s = sample();
        s.cleanup = "api".into();
        s.normalize_numbers = true;
        s.context = true;
        s.use_smart(Smart {
            task: "points".into(),
            custom: "按日期分组".into(),
            ..Default::default()
        });
        assert!(s.smart_mode() && s.cleanup == "preview");
        s.select("test");
        assert!(s.smart.custom.is_empty() && !s.normalize_numbers);
        s.select("local");
        assert!(s.context && s.normalize_numbers && s.smart.custom == "按日期分组");
        assert!(s.cleanup == "preview" && s.smart.task == "points");
    }

    #[test]
    fn drafts_keep_service_keys_shared_and_models_separate() {
        let mut s = sample();
        s.provider = "deepseek".into();
        s.llm_model = "custom-first".into();
        s.llm_key = "first-secret".into();
        s.qwen_hotwords = "本地词".into();
        s.configured_services.push("qwen".into());
        s.asr_profiles[1].provider = "qwen".into();
        s.asr_profiles[1].llm_qwen_model = "cloud".into();
        s.select("test");
        assert!(s.llm_key.is_empty() && s.llm_has_key && s.qwen_hotwords.is_empty());
        assert_eq!(s.llm_qwen_model, "cloud");
        s.llm_key = "cloud-secret".into();
        s.select_provider("deepseek");
        assert_eq!(s.llm_key, "first-secret");
        assert!(s.llm_model.is_empty());
        s.llm_model = "custom-second".into();
        s.select_provider("opencode-go");
        assert!(s.llm_model.is_empty() && s.llm_key.is_empty());
        s.select_provider("deepseek");
        assert_eq!(s.llm_model, "custom-second");
        s.select("local");
        assert_eq!(s.llm_model, "custom-first");
        assert_eq!(s.qwen_hotwords, "本地词");
        s.select("test");
        assert_eq!(s.llm_model, "custom-second");
        let wire = serde_json::to_string(&s).unwrap();
        for key in ["first-secret", "cloud-secret"] {
            assert_eq!(wire.matches(key).count(), 1);
        }
        let restored: Settings = serde_json::from_str(&wire).unwrap();
        assert!(restored.llm_key.is_empty() && restored.service_keys.is_empty());
    }

    #[test]
    fn copy_inherits_rules_and_saved_service_but_never_typed_asr_key() {
        let mut s = sample();
        s.select("test");
        s.active_mut().has_key = true;
        s.active_mut().key = "typed-only".into();
        s.smart.custom = "按日期分组".into();
        s.copy_active("new-copy".into(), "副本".into());
        s.select("new-copy");
        assert!(s.active().key.is_empty());
        assert_eq!(s.active().copy_from, "test");
        assert_eq!(s.smart.custom, "按日期分组");
        s.change_engine("openai");
        assert!(!s.active().has_key && s.active().copy_from.is_empty());
        s.smart.custom.clear();
        s.select("test");
        assert_eq!(s.active().key, "typed-only");
        assert_eq!(s.smart.custom, "按日期分组");
    }

    #[test]
    fn preserves_rules_across_switches() {
        let mut s = sample();
        s.cleanup = "local".into();
        assert!(!s.valid_cleanup());
        s.repeats = true;
        s.select("test");
        assert!(s.remote && !s.repeats && s.cleanup == "api");
        s.select("local");
        assert!(!s.remote && s.repeats && s.cleanup == "local" && s.valid_cleanup());
    }

    #[test]
    fn never_prefills_keys_or_reflects_extra_fields() {
        let mut data = serde_json::to_value(sample()).unwrap();
        data["unknown"] = "ignored".into();
        data["llm_key"] = "ignored".into();
        data["asr_profiles"][0]["key"] = "ignored".into();
        let mut draft: Settings = serde_json::from_value(data).unwrap();
        assert!(draft.llm_key.is_empty() && draft.active().key.is_empty());
        draft.active_mut().key = "typed".into();
        let mut out = vec![];
        Request {
            protocol: 3,
            action: "apply",
            page: "engine",
            probe_id: None,
            settings: Some(&draft),
        }
        .send(&mut out)
        .unwrap();
        assert_eq!(out.iter().filter(|&&b| b == b'\n').count(), 1);
        let value: serde_json::Value = serde_json::from_slice(&out).unwrap();
        assert!(value["settings"].get("unknown").is_none());
        assert_eq!(value["settings"]["asr_profiles"][0]["key"], "typed");
    }
}
