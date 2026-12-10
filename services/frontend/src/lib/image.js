// Client-side image preparation. Phone photos are often larger than the
// 3.75 MB per-image limit of Amazon Bedrock, so large images are downscaled
// and re-encoded as JPEG in the browser before upload. The backend still
// validates every byte; this is only a convenience.

export const ACCEPTED_TYPES = ["image/jpeg", "image/png", "image/webp"];
export const MAX_UPLOAD_BYTES = 3_750_000;
const MAX_DIMENSION = 2048;

function loadImage(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("This file could not be read as an image."));
    };
    img.src = url;
  });
}

function canvasToBlob(canvas, quality) {
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
}

export async function prepareImage(file, maxBytes = MAX_UPLOAD_BYTES) {
  if (!ACCEPTED_TYPES.includes(file.type)) {
    throw new Error("Please choose a JPEG, PNG or WebP photo.");
  }
  if (file.size <= maxBytes) return { blob: file, contentType: file.type, resized: false };

  const img = await loadImage(file);
  const scale = Math.min(1, MAX_DIMENSION / Math.max(img.naturalWidth, img.naturalHeight));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(img.naturalWidth * scale);
  canvas.height = Math.round(img.naturalHeight * scale);
  canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);

  for (const quality of [0.85, 0.75, 0.6, 0.45]) {
    const blob = await canvasToBlob(canvas, quality);
    if (blob && blob.size <= maxBytes) return { blob, contentType: "image/jpeg", resized: true };
  }
  throw new Error("Photo is too large even after compression. Please use a smaller image.");
}
