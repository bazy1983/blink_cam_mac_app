"""Draw the app icon (AppIcon.icns) with AppKit. Run: .venv/bin/python packaging/make_icon.py"""
import subprocess, tempfile
from pathlib import Path
from AppKit import (NSBezierPath, NSBitmapImageRep, NSColor, NSGradient, NSGraphicsContext,
                    NSImage, NSImageSymbolConfiguration, NSMakeRect, NSPNGFileType, NSCompositingOperationSourceOver)

OUT = Path(__file__).parent / "AppIcon.icns"

def render(px: int) -> bytes:
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, px, px, 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    s = px / 1024.0
    # macOS icon grid: 824pt rounded square centred in 1024.
    body = NSMakeRect(100 * s, 100 * s, 824 * s, 824 * s)
    path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(body, 185 * s, 185 * s)
    NSGradient.alloc().initWithStartingColor_endingColor_(
        NSColor.colorWithSRGBRed_green_blue_alpha_(0.13, 0.55, 0.98, 1),
        NSColor.colorWithSRGBRed_green_blue_alpha_(0.05, 0.22, 0.62, 1)).drawInBezierPath_angle_(path, -90)
    cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(420 * s, 0.3)
    sym = NSImage.imageWithSystemSymbolName_accessibilityDescription_("video.fill", None).imageWithSymbolConfiguration_(cfg)
    w, h = sym.size().width, sym.size().height
    tinted = NSImage.alloc().initWithSize_(sym.size())
    tinted.lockFocus()
    sym.drawInRect_(NSMakeRect(0, 0, w, h))
    NSColor.whiteColor().set()
    from AppKit import NSRectFillUsingOperation, NSCompositingOperationSourceAtop
    NSRectFillUsingOperation(NSMakeRect(0, 0, w, h), NSCompositingOperationSourceAtop)
    tinted.unlockFocus()
    tinted.drawInRect_fromRect_operation_fraction_(
        NSMakeRect((px - w) / 2, (px - h) / 2, w, h), NSMakeRect(0, 0, 0, 0), NSCompositingOperationSourceOver, 1.0)
    NSGraphicsContext.restoreGraphicsState()
    return bytes(rep.representationUsingType_properties_(NSPNGFileType, {}))

with tempfile.TemporaryDirectory() as tmp:
    iconset = Path(tmp) / "AppIcon.iconset"
    iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            (iconset / name).write_bytes(render(size * scale))
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(OUT)], check=True)
print("wrote", OUT)
