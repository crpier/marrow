//! Validate the draft before dispatch. Roam text submissions must never silently omit images.
use super::{MAX_DRAFT_BYTES, PiModel};
use crate::document::ImageReference;
use serde_json::Value;
use std::io::Cursor;

#[cfg(test)]
mod tests;

const MAX_IMAGE_BYTES: usize = 8 * 1024 * 1024;
const MAX_IMAGES: usize = 16;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PiDeliveryKind {
    Prompt,
    FollowUp,
    Steer,
}

pub struct PiDelivery {
    pub id: u64,
    pub kind: PiDeliveryKind,
    pub message: PiMessage,
}

pub struct PiMessage {
    text: String,
    has_images: bool,
}

impl PiMessage {
    pub(crate) fn new(text: String, images: &[&ImageReference]) -> Result<Self, &'static str> {
        if text.len() > MAX_DRAFT_BYTES {
            return Err("Pi message text exceeds the draft limit");
        }
        if images.len() > MAX_IMAGES
            || images.iter().map(|image| image.bytes.len()).sum::<usize>() > MAX_IMAGE_BYTES
        {
            return Err("Pi image payload exceeds 16 attachments or 8 MiB total");
        }
        for image in images {
            let reader = image::ImageReader::new(Cursor::new(image.bytes.as_ref()))
                .with_guessed_format()
                .map_err(|_| "Cannot read Pi image format")?;
            let mime = match reader.format() {
                Some(image::ImageFormat::Png) => "image/png",
                Some(image::ImageFormat::Jpeg) => "image/jpeg",
                Some(image::ImageFormat::Gif) => "image/gif",
                _ => return Err("Pi image must be PNG, JPEG or GIF"),
            };
            if mime != image.mime_type.as_ref() {
                return Err("Pi image MIME type does not match the payload");
            }
            let (width, height) = reader
                .into_dimensions()
                .map_err(|_| "Pi image has an invalid header")?;
            if width == 0 || height == 0 || u64::from(width) * u64::from(height) > 40_000_000 {
                return Err("Pi image dimensions are invalid or exceed 40 megapixels");
            }
        }
        Ok(Self {
            text,
            has_images: !images.is_empty(),
        })
    }

    pub fn text(&self) -> &str {
        &self.text
    }

    pub(crate) fn has_images(&self) -> bool {
        self.has_images
    }

    pub(crate) fn validate_model(&self, model: Option<&PiModel>) -> Result<(), &'static str> {
        if self.has_images() && !model.is_some_and(|model| model.accepts_images()) {
            return Err("The active Pi model does not advertise image input");
        }
        Ok(())
    }
}

pub(super) fn remote_queue(value: &Value) -> Option<(Vec<String>, Vec<String>)> {
    fn texts(value: &Value) -> Option<Vec<String>> {
        let values = value.as_array()?;
        Some(
            values
                .iter()
                .take(256)
                .filter_map(Value::as_str)
                .map(str::to_owned)
                .collect(),
        )
    }
    Some((texts(&value["steering"])?, texts(&value["followUp"])?))
}
