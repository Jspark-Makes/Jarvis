# JARVIS Launcher and File Tools

## Current controls

- **F8** opens the conversion wheel. Choose files in the file picker or drag files onto the wheel, then choose an output format.
- **F9** opens the file tools wheel. Choose files or drop them onto the wheel; the available actions depend on file type and installed converters.
- **Shift + right-click** opens the JARVIS launcher. Hover a category to reveal its second ring. Use the mouse or arrow keys and Enter; Escape closes it.
- In the Applications list, right-click an item to pin or unpin it. Use **Add shortcut** for an exact `.lnk`, `.url`, or `.exe` path. Add folders through the Folders category or drag them onto the launcher.
- In the Gestures category, camera mode can be enabled or stopped. Enabling asks first and shows a persistent red **CAMERA ACTIVE** indicator. When available: open palm opens the launcher, point moves selection within the wheel, pinch or thumbs-up selects, swipe changes the ring selection, and closed hand closes the wheel.

The radial window is positioned around the pointer and clamped to the current display's available geometry. Windows shortcuts and registered App Paths are discovered by reading their actual paths. Favorites and recent apps are stored in local Qt settings.

## Local voice handling

JARVIS can open an unambiguous application name from the discovered shortcut cache without calling Gemini or Ollama. A request such as “convert these images to WebP” opens a local file picker and runs the conversion locally. Requests that cannot be safely resolved continue through the existing JARVIS command path.

## File support and availability

- **Images:** PNG, JPG/JPEG, WebP, and BMP conversion; centered crop, rotate, resize, and JPEG compression. Pillow is loaded only when an image operation runs. Edited images are previewed before keeping the generated output.
- **Audio/video:** FFmpeg conversion, compression, and trimming when FFmpeg is available. Processing runs in one background job; cancellation terminates an active FFmpeg conversion.
- **PDF:** Merge, split, compress, and text extraction when `pypdf` or `PyPDF2` is installed.
- **Office/text documents:** conversions when LibreOffice is installed; PDF-to-text can also use `pdfplumber`, `pypdf`, or `PyPDF2`.
- **OCR:** unavailable unless an OCR engine and a supported image/PDF bridge are installed. The launcher does not claim OCR succeeded when no engine exists.

At the time of this check, this environment has Pillow and FFmpeg. It does not have `pypdf`, `PyPDF2`, `pdfplumber`, `python-docx`, LibreOffice, or Tesseract. No dependencies were installed.

Every generated file is written beside its source with a unique name. Source files are never overwritten. Jobs run one at a time, display per-file progress, and can be cancelled between files or during FFmpeg processing.

## Not implemented in this build

Hand gesture mode uses MediaPipe and OpenCV. The Windows release build installs and bundles its compatible MediaPipe version; camera access remains off until explicitly enabled. Gesture calibration/sensitivity controls, the exact Shift-drag gestures, custom per-app keyboard bindings, custom icon editing, PDF OCR, and a full preview/editor for every document or media operation are not implemented. The existing JARVIS camera preview remains a separate feature.

## WhatsApp removal scope

The dedicated OpenWA bridge, WhatsApp call plugin, dashboard webhook, startup greeting, settings field, and JARVIS message-dispatch path have been removed. Existing user configuration files were left untouched. The generic application launcher may still open WhatsApp as a standalone desktop application; JARVIS message sending explicitly rejects WhatsApp.
