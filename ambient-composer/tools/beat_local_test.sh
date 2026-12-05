#!/usr/bin/env bash
# Feasibility test: can this Mac run the ACE-Step 1.5 music model locally?
#   bash ambient-composer/tools/beat_local_test.sh
# Installs ACE-Step into ~/ace-step-1.5 (with its own Python 3.12; your system Python is
# untouched), downloads the model (~10 GB, first time only), generates ONE 30-second
# instrumental, and reports time + memory. The beat is saved to your Desktop.
# Everything is logged to ~/ace_step_test.log. Delete ~/ace-step-1.5 to undo.
set -uo pipefail
LOG="$HOME/ace_step_test.log"
: > "$LOG"
exec > >(tee -a "$LOG") 2>&1
DIR="$HOME/ace-step-1.5"
say() { echo; echo "==> $*"; }
fail() { echo; echo "!!! $*"; echo "!!! Send me the file ~/ace_step_test.log (or the lines above)."; exit 1; }

say "Checking this Mac"
[ "$(uname)" = "Darwin" ] || fail "This test is for macOS."
echo "    chip: $(sysctl -n machdep.cpu.brand_string)  arch: $(uname -m)"
echo "    memory: $(( $(sysctl -n hw.memsize) / 1024 / 1024 / 1024 )) GB   macOS: $(sw_vers -productVersion)"
echo "    free disk: $(df -h "$HOME" | awk 'NR==2{print $4}')"
[ "$(uname -m)" = "arm64" ] || echo "    (not Apple Silicon: this will be very slow)"

say "Installing uv (Python package manager) if needed"
if ! command -v uv >/dev/null; then
  command -v brew >/dev/null || fail "Homebrew is missing; install it from https://brew.sh first."
  brew install uv || fail "Could not install uv."
fi
uv --version

say "Getting ACE-Step 1.5 (into $DIR)"
if [ ! -d "$DIR/.git" ]; then
  git clone --depth 1 https://github.com/ACE-Step/ACE-Step-1.5.git "$DIR" || fail "git clone failed."
else
  (cd "$DIR" && git pull --ff-only) || echo "    (could not update; using the existing copy)"
fi
cd "$DIR" || fail "Missing $DIR"

say "Installing ACE-Step's libraries with Python 3.12 (first time: several minutes)"
T0=$(date +%s)
uv python install 3.12 || fail "Could not install Python 3.12 for ACE-Step."
uv sync --python 3.12 || fail "Installing ACE-Step's libraries failed (see above)."
echo "    done in $(( $(date +%s) - T0 )) s"

say "Downloading the model (~10 GB, first time only)"
T0=$(date +%s)
uv run --python 3.12 acestep-download || fail "Model download failed (see above)."
uv run --python 3.12 acestep-download --model acestep-5Hz-lm-0.6B || echo "    (0.6B planner download failed; the test will report it)"
echo "    done in $(( $(date +%s) - T0 )) s"

cat > "$DIR/ms_local_test.py" <<'PY'
import os, resource, shutil, sys, time, traceback
os.environ.setdefault("ACESTEP_LM_BACKEND", "mlx")
root = os.getcwd()
t_start = time.time()
def peak_gb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 3  # bytes on macOS
try:
    from acestep.handler import AceStepHandler
    from acestep.llm_inference import LLMHandler
    from acestep.inference import GenerationParams, GenerationConfig, generate_music
    import torch
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    print("device:", device, "| torch", torch.__version__, flush=True)
    t = time.time()
    dit = AceStepHandler()
    print("DiT init:", dit.initialize_service(project_root=root, config_path="acestep-v15-turbo", device=device), flush=True)
    print(f"  DiT loaded in {time.time() - t:.0f}s, peak memory {peak_gb():.1f} GB", flush=True)
    t = time.time()
    llm = LLMHandler()
    print("LM init:", llm.initialize(checkpoint_dir=os.path.join(root, "checkpoints"),
                                     lm_model_path="acestep-5Hz-lm-0.6B", backend="mlx", device=device), flush=True)
    print(f"  planner loaded in {time.time() - t:.0f}s, peak memory {peak_gb():.1f} GB", flush=True)
    params = GenerationParams(task_type="text2music",
                              caption="Instrumental lo-fi hip hop beat, chill and warm, Rhodes piano, deep bass, "
                                      "crisp laid-back drums, 85 BPM. No vocals, studio quality, clean mix.",
                              lyrics="[Instrumental]", instrumental=True, bpm=85, duration=30.0,
                              inference_steps=8, shift=3.0, seed=42, thinking=True)
    config = GenerationConfig(batch_size=1, audio_format="wav", use_random_seed=False)
    t = time.time()
    res = generate_music(dit, llm, params, config, save_dir=os.path.join(root, "ms_test_out"))
    gen_s = time.time() - t
    print("success:", getattr(res, "success", None), "| error:", getattr(res, "error", None), flush=True)
    audios = getattr(res, "audios", None) or []
    out = None
    if audios:
        out = os.path.expanduser("~/Desktop/music_studio_test_beat.wav")
        shutil.copy(audios[0]["path"], out)
    print("\n=== RESULT ===")
    print(f"generation time for a 30 s beat: {gen_s:.0f} s")
    print(f"total time incl. loading: {time.time() - t_start:.0f} s")
    print(f"peak memory of the process: {peak_gb():.1f} GB")
    print("saved:", out or "NOTHING (no audio returned)")
except Exception:
    print("\n=== RESULT ===\nFAILED after", f"{time.time() - t_start:.0f}s", "| peak memory", f"{peak_gb():.1f} GB")
    traceback.print_exc()
    sys.exit(1)
PY

say "Generating one 30-second test beat (watch: the Mac may get slow)"
sysctl vm.swapusage
uv run --python 3.12 python ms_local_test.py || fail "Generation failed (details above)."
echo; sysctl vm.swapusage
say "Done. Listen to music_studio_test_beat.wav on your Desktop, and send me the RESULT lines above."
