"""Build the Windows diagnostic host from an existing Release build in a VS developer shell."""
import argparse
from pathlib import Path
import re
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--smooth-scroll", action="store_true", help="Trace GridWidget motion and allow original-scrolling comparison")
parser.add_argument("--no-probes", action="store_true", help="Build a separate host without timing probes or frame tracing")
args = parser.parse_args()
if args.no_probes and args.smooth_scroll:
    parser.error("--smooth-scroll tracing requires probes")
port = Path(__file__).resolve().parents[1]
out = port / "out"
variant = "no-probes" if args.no_probes else "performance"
work = out / variant
work.mkdir(exist_ok=True)
manifest = (out / "build.ninja").read_text(encoding="utf-8")
cache = (out / "CMakeCache.txt").read_text(encoding="utf-8")
ninja = re.search(r"^CMAKE_MAKE_PROGRAM:FILEPATH=(.+)$", cache, re.M)[1]
rules = ["include CMakeFiles/rules.ninja"]

# Reuse the exact flags and libraries of the built host. Keep generated sources, objects
# and link output separate so the next regular build cannot pick up diagnostic code.
link = re.search(r"^build bin/SingStarUltimateParty.exe:.*(?:\n  .*)*", manifest, re.M)[0]


def instrument(suffix, edits, extra=""):
    global link
    pattern = rf"^build (\S+/{re.escape(suffix)}\.obj): (\S+) (.+?) \|\| .*$(?:\n  .*)*"
    match = re.search(pattern, manifest, re.M)
    if not match:
        raise RuntimeError(f"Missing build rule for {suffix}")
    obj, compiler, source = match.groups()
    path = Path(source.replace("$:", ":").replace("$ ", " "))
    code = path.read_text(encoding="utf-8")
    for before, after in edits:
        if code.count(before) != 1:
            raise RuntimeError(f"Check instrumentation site in {path}: {before}")
        code = code.replace(before, after)
    generated = code if args.no_probes else '#include "frame_trace.h"\n' + code + extra
    target_path = work / path.name
    if not target_path.exists() or target_path.read_text(encoding="utf-8") != generated:
        target_path.write_text(generated, encoding="utf-8")
    target = variant + "/" + path.name
    options = match[0].split("\n", 1)[1].replace(obj.replace("/", "\\"), target + ".obj")
    # The guest kernel directory also contains time.h, which shadows the Windows CRT.
    if suffix != "kernel/time.cpp":
        options = options.replace("  INCLUDES = ", f'  INCLUDES = -I"{path.parent.as_posix()}" ')
    rules.append(f"build {target}.obj: {compiler} {target}\n{options}")
    link = link.replace(obj, target + ".obj")


def link_host():
    global link
    link = link.replace("bin/SingStarUltimateParty", f"{variant}/SingStarUltimateParty")
    link = link.replace(r"bin\SingStarUltimateParty", rf"{variant}\SingStarUltimateParty")
    link = link.replace("CMakeFiles\\shadps4.rsp", f"{variant}/diagnostic.rsp")
    rules.append("""rule diagnostic_link
      command = lld-link.exe /nologo @$RSP_FILE /out:$TARGET_FILE $LINK_FLAGS /MANIFEST:EMBED,ID=1
      rspfile = $RSP_FILE
      rspfile_content = $in $LINK_PATH $LINK_LIBRARIES""")
    link = link.replace("CXX_EXECUTABLE_LINKER__shadps4_Release", "diagnostic_link")
    rules.append(re.sub(r" \|\| .*", "", link))
    (work / "trace.ninja").write_text("\n\n".join(rules) + "\n", encoding="utf-8")
    subprocess.run([ninja, "-f", f"{variant}/trace.ninja", f"{variant}/SingStarUltimateParty.exe"],
                   cwd=out, check=True)


if args.no_probes:
    # Reverse only the video output changes in a private copy. Other patches
    # also touch the clock and decoder files, so target their probe sites below.
    import os
    import shutil
    import tempfile

    libs = port / ".deps/shadPS4/src/core/libraries"
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        video = Path(tmp) / "src/core/libraries/videoout"
        video.mkdir(parents=True)
        for name in ("driver.cpp", "driver.h", "video_out.cpp"):
            shutil.copyfile(libs / "videoout" / name, video / name)
        subprocess.run(["git", "apply", "--no-index", "-R", "--include=src/core/libraries/videoout/*",
                        port / "patches/0006-frame-pacing-probe.patch"], cwd=tmp, check=True,
                       env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(work)))
        for name in ("driver.cpp", "video_out.cpp"):
            src = (libs / "videoout" / name).read_text(encoding="utf-8")
            clean = (video / name).read_text(encoding="utf-8")
            if "NoteGameFlip" in clean or "PacingProbe" in clean:
                raise RuntimeError("Video output probe still present")
            instrument("videoout/" + name, [(src, clean)])

    instrument("kernel/time.cpp", [
        ("#ifdef _WIN64\nnamespace {\n\n// Return addresses in CUSA00501",
         "#if 0\nnamespace {\n\n// Return addresses in CUSA00501"),
        ("    NoteGameClockCall(static_cast<const u64*>(_AddressOfReturnAddress()));", ""),
        ("#ifdef _WIN64\n#define PROBED_CLOCK", "#if 0\n#define PROBED_CLOCK"),
    ])
    for name, count in (("audio/audioout.cpp", 2), ("videodec/videodec.cpp", 1)):
        src = (libs / name).read_text(encoding="utf-8")
        calls = re.findall(r"SingStarHost::CadenceProbe::NoteKeyed\([^;]+;", src)
        if len(calls) != count:
            raise RuntimeError(f"Check probe calls in {name}")
        instrument(name, [(call, "") for call in calls])
    link_host()
    raise SystemExit(0)


if args.smooth_scroll:
    instrument("classic_scoring.cpp", [
        ('#include "smooth_scroll.inl"', '#define SINGSTAR_SCROLL_TRACE\n#include "smooth_scroll.inl"'),
        ("if (InstallShelfScroll(*eboot)) {", """if (std::getenv("SINGSTAR_ORIGINAL_SCROLL")) {
        LOG_INFO(Loader, "GridWidget: original scrolling");
    } else if (InstallShelfScroll(*eboot)) {"""),
    ])

instrument("sdl_window.cpp", [
    ("if (Libraries::Mouse::PushSDLEvent(event)", """if (event.type == SDL_EVENT_KEY_DOWN &&
        event.key.key == SDLK_F8 && !event.key.repeat) {
        FrameTrace::Record("marker");
    }
    if (Libraries::Mouse::PushSDLEvent(event)"""),
    ("controllers.TryOpenSDLControllers();\n        break;", """{
        const auto connect = FrameTrace::Clock::now();
        controllers.TryOpenSDLControllers();
        FrameTrace::Record("controller", connect);
        } break;"""),
], '\n#include "display_clock.inl"\n')
instrument("renderer_vulkan/vk_swapchain.cpp", [
    ("void Swapchain::SetSurfaceProperties() {", """void Swapchain::SetSurfaceProperties() {
    FrameTrace::Record("mode", FrameTrace::Clock::now(), unsigned(present_mode));"""),
])
instrument("renderer_vulkan/vk_presenter.cpp", [
    ("Presenter::~Presenter() {", """#include "shelf_trace.inl"

Presenter::~Presenter() {"""),
    ("flip_scheduler.Finish();\n    Check(draw_scheduler", """flip_scheduler.Finish();
    Shelf::pool = {};
    Check(draw_scheduler"""),
    ("// Recreate the swapchain if the window was resized.", """static std::atomic_uint sequence{};
    const unsigned id = ++sequence;
    auto stage = FrameTrace::Clock::now();
    auto finish = [&](const char* name) {
        FrameTrace::Record(name, stage, 0, 0, id);
        stage = FrameTrace::Clock::now();
    };
    std::shared_ptr<Shelf::Strips> strips;
    // Recreate the swapchain if the window was resized."""),
    ("// Reset fence for queue submission.", """finish("acquire");
    // Reset fence for queue submission."""),
    ("if (capture_with_overlays_count > 0) {", """finish("compose");
        const bool measure = std::getenv("SINGSTAR_FRAME_TRACE") && extent.width >= 160 &&
                             extent.height >= 160 && !std::getenv("SINGSTAR_NO_STRIPS");
        if (capture_with_overlays_count > 0 || measure) {
            if (capture_with_overlays_count > 0) {"""),
    ("const vk::ImageMemoryBarrier to_transfer{", """}
            const vk::ImageMemoryBarrier to_transfer{"""),
    ("""CopyImageToReadback(cmdbuf, swapchain_image, vk::ImageLayout::eTransferSrcOptimal,
                                readback);""", """if (pending_screenshot) {
                CopyImageToReadback(cmdbuf, swapchain_image, vk::ImageLayout::eTransferSrcOptimal,
                                    *pending_screenshot);
            }
            if (measure) {
                strips = Shelf::Acquire(instance, id, extent, swapchain.GetHDR());
                if (strips) strips->Copy(cmdbuf, swapchain_image);
            }"""),
    ("// Flush vulkan commands.\n    if (pending_screenshot)", """if (strips || id % 30 == 1) {
        scheduler.DeferPriorityOperation([strips, id]() {
            if (strips) {
                Shelf::Analyze(*strips);
                strips->busy = false;
            }
            if (id % 30 == 1) FrameTrace::SampleDisplayClock(id);
        });
    }
    finish("probe");
    // Flush vulkan commands.
    if (pending_screenshot)"""),
    ("// Present to swapchain.", """finish("submit");
    // Present to swapchain."""),
    ("if (!swapchain.Present()) {", """finish("lock");
        if (!swapchain.Present()) {"""),
    ("free_frame();\n    if (!is_reusing_frame", """finish("present");
    free_frame();
    if (!is_reusing_frame"""),
])
instrument("cadence_probe.cpp", [
    ("void NoteGuestCall(const char* source, const void* return_slot) {",
     """void NoteGuestCall(const char* source, const void* return_slot) {
    static const bool skip = std::getenv("SINGSTAR_SKIP_CADENCE") != nullptr;
    if (skip) return;"""),
    ("void NoteKeyed(const char* source, u64 key) {",
     """void NoteKeyed(const char* source, u64 key) {
    static const bool skip = std::getenv("SINGSTAR_SKIP_CADENCE") != nullptr;
    if (skip) return;"""),
])
instrument("videoout/driver.cpp", [
    ("pacing_probe.game.Note", 'FrameTrace::Record("game");\n    pacing_probe.game.Note'),
    ("pacing_probe.ready.Note", 'FrameTrace::Record("ready");\n        pacing_probe.ready.Note'),
    ("const auto tick = PacingClock::now();",
     'const auto tick = PacingClock::now();\n        FrameTrace::Record("tick");'),
    ("Flip(request);", 'Flip(request);\n                FrameTrace::Record("flip", present_start);'),
])
instrument("kernel/time.cpp", [
    ("PreviewWait::wake.wait_for(lock, duration, [] {", """const auto begin = FrameTrace::Clock::now();
        const bool joining = PreviewWait::wake.wait_for(lock, duration, [] {"""),
    ("remain = std::chrono::nanoseconds::zero();", """remain = std::chrono::nanoseconds::zero();
        FrameTrace::Record(joining ? "preview_wake" : "preview_timeout", begin);"""),
])
instrument("hang_probe.cpp", [
    ("t_slot->active = false;", """t_slot->active = false;
        if (Clock::now() - t_slot->since >= std::chrono::milliseconds(2) &&
            (t_slot->thread_name == "Game:Main" || t_slot->thread_name == "MpPipeAudio")) {
            std::string label = t_slot->thread_name == "Game:Main" ? "main_" : "pipe_";
            label += std::string(t_slot->kind) + "_" + t_slot->name;
            std::replace_if(label.begin(), label.end(), [](char c) {
                return c == ',' || c == '\\n' || c == '\\r' || c == '"';
            }, '_');
            FrameTrace::Record(label.c_str(), t_slot->since, 0, 0, t_slot->host_tid);
        }"""),
])
instrument("audiodec/audiodec.cpp", [
    ("struct State {", """struct AudioTimer {
    const char* event;
    FrameTrace::Clock::time_point start = FrameTrace::Clock::now();
    ~AudioTimer() {
        static thread_local const bool main = Common::GetCurrentThreadName() == "Game:Main";
        FrameTrace::Record(event, start, main, GetCurrentProcessorNumber(), GetCurrentThreadId());
    }
};

struct State {"""),
    ('#include "common/elf_info.h"', '''#include "common/elf_info.h"
#include "common/thread.h"
#include <windows.h>'''),
    ("ret = CreateAacDecoder(ctrl);", """{
            AudioTimer timing{"aac_create"};
            ret = CreateAacDecoder(ctrl);
        }"""),
    ("if (g_state.decoders.erase(handle) == 0)", """AudioTimer timing{"audio_delete"};
    if (g_state.decoders.erase(handle) == 0)"""),
    ("AacSideband sideband{};", """AudioTimer timing{"aac_decode"};
    AacSideband sideband{};"""),
])
instrument("videodec/videodec.cpp", [
    ("return decoder->Decode(*pInputDataIn, *pFrameBufferInOut, *pPictureInfoOut);",
     """const auto begin = FrameTrace::Clock::now();
    const auto result = decoder->Decode(*pInputDataIn, *pFrameBufferInOut, *pPictureInfoOut);
    if (result == 0 && pPictureInfoOut->isValid) {
        FrameTrace::Record("video", begin, pPictureInfoOut->frameWidth, pPictureInfoOut->frameHeight);
    } else {
        FrameTrace::Record("decode_empty", begin);
    }
    return result;"""),
])
instrument("song_folders.cpp", [
    ("auto& file = Host(it->path);", """const auto begin = FrameTrace::Clock::now();
                auto& file = Host(it->path);"""),
    ("if (got < count) {", """const auto& path = m_pack->paths[it->path].native();
                if (path.ends_with(L"video.mp4")) FrameTrace::Record("song_read", begin);
                if (path.ends_with(L"preview.mp4")) {
                    const bool audio = path.ends_with(L"audiopreview.mp4");
                    FrameTrace::Record("preview_read", begin, audio, unsigned(got), unsigned(it->path));
                }
                if (got < count) {"""),
])
link_host()
