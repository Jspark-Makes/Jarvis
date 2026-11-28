# JARVIS Hand Gesture Guide

## Turn gestures on or off

1. Open the floating JARVIS companion's **Apps** menu.
2. Open **Gestures** and choose **Enable camera mode**.
3. Accept the camera prompt. JARVIS processes low-resolution frames in memory
   and does not save webcam footage.
4. Choose **Disable** from the same menu to stop camera tracking.

The camera indicator stays visible while tracking is active. If the camera
cannot be opened or the optional tracking dependencies are unavailable, JARVIS
reports that status and leaves tracking off.

## Current gestures

| Gesture | Action |
| --- | --- |
| Open palm | Show the launcher |
| Point | Move the launcher pointer |
| Pinch | Select the item under the pointer |
| Swipe left/right | Change launcher category |
| Closed hand | Dismiss the launcher |
| Thumbs up | Activate the current item or show favorites |

Point movement uses light smoothing to reduce camera jitter. Intentional
gestures must be detected across multiple frames and are subject to cooldowns.
Keep the hand visible and move it clearly for swipes. Mouse and keyboard
controls remain available at all times.

Live camera recognition still needs verification on the target PC and webcam;
the automated tests cover gesture classification, smoothing, swipe thresholds,
and panel behavior without recording camera footage.
