//! One corrective request for local compaction. Never inspect a prior turn for a summary.
use crate::session::turn_context::TurnContext;
use crate::stream_events_utils::last_assistant_message_from_item;
use codex_analytics::CompactionPhase;
use codex_protocol::error::CodexErr;
use codex_protocol::error::CodexErrKind;
use codex_protocol::error::CodexErrorDetails;
use codex_protocol::models::MessagePhase;
use codex_protocol::models::ResponseItem;
use codex_protocol::protocol::TokenUsage;
use std::time::Instant;

pub(super) const REMINDER: &str = "Return the complete handoff summary now as plain text. Do not call tools or provide a progress update.";

pub(super) fn validate(output: &[ResponseItem]) -> Result<String, &'static str> {
    if output.iter().any(|item| {
        matches!(
            item,
            ResponseItem::FunctionCall { .. }
                | ResponseItem::CustomToolCall { .. }
                | ResponseItem::LocalShellCall { .. }
                | ResponseItem::ToolSearchCall { .. }
                | ResponseItem::WebSearchCall { .. }
                | ResponseItem::ImageGenerationCall { .. }
        )
    }) {
        return Err("tool_call");
    }
    let message = output
        .iter()
        .rev()
        .find(|item| matches!(item, ResponseItem::Message { role, .. } if role == "assistant"));
    match message {
        None if output.is_empty() => Err("empty_output"),
        None if output
            .iter()
            .all(|item| matches!(item, ResponseItem::Reasoning { .. })) =>
        {
            Err("reasoning_only")
        }
        None => Err("missing_message"),
        Some(ResponseItem::Message {
            phase: Some(MessagePhase::Commentary),
            ..
        }) => Err("commentary"),
        Some(ResponseItem::Message {
            phase: Some(MessagePhase::PartialAnswer),
            ..
        }) => Err("partial_answer"),
        Some(ResponseItem::Message {
            status: Some(status),
            ..
        }) if status != "completed" => Err("unfinished_message"),
        Some(item) => last_assistant_message_from_item(item, false).ok_or("empty_text"),
    }
}

// Only a rejected tool parameter may change request shape. Do not reinterpret
// general 400s, policy decisions, quota errors or transport failures.
pub(super) fn tool_parameter_rejected(err: &CodexErr) -> bool {
    let body = match err.details() {
        CodexErrorDetails::InvalidRequest(body) => body,
        CodexErrorDetails::UnexpectedStatus(response)
            if matches!(response.status.as_u16(), 400 | 422) =>
        {
            &response.body
        }
        _ => return false,
    };
    let parsed = serde_json::from_str::<serde_json::Value>(body).ok();
    let error = parsed.as_ref().map(|v| v.get("error").unwrap_or(v));
    if let Some(param) = error.and_then(|e| e.get("param")).and_then(|v| v.as_str()) {
        return matches!(param, "tool_choice" | "parallel_tool_calls" | "tools")
            || param.starts_with("tools[")
            || param.starts_with("tools.")
            || param.starts_with("tool_choice.");
    }
    let message = error
        .and_then(|e| e.get("message"))
        .and_then(|v| v.as_str())
        .unwrap_or(body)
        .to_ascii_lowercase();
    [
        "tool_choice",
        "parallel_tool_calls",
        "tool choice",
        "tools parameter",
        "tools are not supported",
    ]
    .iter()
    .any(|k| message.contains(k))
        && [
            "support",
            "invalid",
            "not allowed",
            "unknown",
            "unexpected",
            "must be",
            "not permitted",
            "unrecognized",
        ]
        .iter()
        .any(|k| message.contains(k))
}

pub(super) struct Audit {
    thread: String,
    pub id: String,
    start: Instant,
    pub cause: Option<&'static str>,
    pub rejection: Option<&'static str>,
    pub usage: [Option<TokenUsage>; 2],
}

impl Audit {
    pub fn new(thread: String) -> Self {
        Self {
            thread,
            id: String::new(),
            start: Instant::now(),
            cause: None,
            rejection: None,
            usage: [None, None],
        }
    }

    pub fn record_usage(&mut self, usage: Option<&TokenUsage>) {
        self.usage[usize::from(self.cause.is_some())] = usage.cloned();
    }

    pub fn emit(
        &self,
        turn: &TurnContext,
        phase: CompactionPhase,
        state: &str,
        error: Option<&CodexErr>,
    ) {
        // Keep a fixed payload, never request/response text, arguments or provider error bodies.
        let event = serde_json::json!({
            "id": self.id, "thread": self.thread, "turn": turn.sub_id, "model": turn.model_info().slug,
            "phase": phase, "state": state, "fallback": self.cause.is_some(),
            "cause": self.cause, "rejection": self.rejection,
            "error_kind": error.map(CodexErrKind::from),
            "elapsed_ms": self.start.elapsed().as_millis(),
            "primary": self.usage[0], "retry": self.usage[1],
        });
        tracing::info!(target: "codex_core::local_compaction_v3", thread_id = %self.thread, "local_compaction_v3 {event}");
    }
}
