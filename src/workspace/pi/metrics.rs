use serde_json::Value;
#[derive(Clone, Debug, Default)]
pub struct PiSessionStats {
    pub(crate) context: Option<(Option<u64>, u64)>,
    pub(crate) context_estimated: bool,
    pub(crate) input: Option<u64>,
    pub(crate) output: Option<u64>,
    pub(crate) cache_read: Option<u64>,
    pub(crate) cache_write: Option<u64>,
    pub(crate) total: Option<u64>,
    pub(crate) cost: Option<f64>,
}

impl PiSessionStats {
    pub(super) fn parse(value: &Value) -> Self {
        let usage = &value["tokens"];
        let context = &value["contextUsage"];
        Self {
            context: context["contextWindow"]
                .as_u64()
                .filter(|&window| window > 0)
                .map(|window| (context["tokens"].as_u64(), window)),
            context_estimated: false,
            input: usage["input"].as_u64(),
            output: usage["output"].as_u64(),
            cache_read: usage["cacheRead"].as_u64(),
            cache_write: usage["cacheWrite"].as_u64(),
            total: usage["total"].as_u64(),
            cost: nonnegative(&value["cost"]),
        }
    }

    pub(in crate::workspace) fn set_compaction_context(
        &mut self,
        estimated: Option<u64>,
        model_window: Option<u64>,
    ) {
        let window = model_window.or(self.context.map(|(_, window)| window));
        self.context = window.map(|window| (estimated, window));
        self.context_estimated = estimated.is_some() && self.context.is_some();
    }
}

fn finite(value: f64) -> Option<f64> {
    (value.is_finite() && value >= 0.0).then_some(value)
}
fn nonnegative(value: &Value) -> Option<f64> {
    finite(value.as_f64()?)
}
