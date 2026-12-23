use super::*;
use image::{ExtendedColorType, ImageEncoder as _, codecs::png::PngEncoder};
fn png(red: u8) -> ImageReference {
    let mut bytes = Vec::new();
    PngEncoder::new(&mut bytes)
        .write_image(&[red, 2, 4], 1, 1, ExtendedColorType::Rgb8)
        .unwrap();
    ImageReference {
        bytes: bytes.into(),
        mime_type: "image/png".into(),
        label: "[picture]".into(),
        filename: None,
        pixel_size: None,
    }
}

#[test]
fn image_payload_rejects_bad_headers_mismatched_mime_and_oversize() {
    let mut image = png(1);
    image.mime_type = "image/gif".into();
    assert!(
        matches!(PiMessage::new(String::new(), &[&image]), Err(error) if error.contains("MIME"))
    );
    image.mime_type = "image/png".into();
    image.bytes = image.bytes[..8].into();
    assert!(
        matches!(PiMessage::new(String::new(), &[&image]), Err(error) if error.contains("invalid header"))
    );
    image.bytes = vec![0; MAX_IMAGE_BYTES + 1].into();
    assert!(
        matches!(PiMessage::new(String::new(), &[&image]), Err(error) if error.contains("8 MiB"))
    );
}
