"""The changes to the SDK's own files. Every one must still find its place, so a new SDK version can't lose one quietly."""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])


def sub(name, *pairs):
    p = root / name
    s = p.read_text(encoding="utf-8")
    for a, b in pairs:
        assert s.count(a) == 1, f"{name}: {s.count(a)} of {a[:70]!r}"
        s = s.replace(a, b)
    p.write_text(s, encoding="utf-8")


sub("main/app.c",
    ('#include "app.h"\n', '#include "app.h"\n#include "morpheus_pair.h"\n'),
    # The device is its own set-up: no Muse app, no Link pairing.
    ('    boot_finish_late(setup_complete);\n    s_setup_stage = setup_complete ? "done" : "idle";\n    ui_set_ble("musegadgets");\n',
     '    if (!setup_complete) {\n        setup_complete = morpheus_pair_ensure();\n        mg_glue_setup_changed();\n    }\n'
     '    boot_finish_late(setup_complete);\n    s_setup_stage = setup_complete ? "done" : "idle";\n    ui_set_ble("musegadgets");\n'),
    ('        run_deferred_resets();\n        gadget_clear_poll();\n        vTaskDelay(pdMS_TO_TICKS(1000));\n',
     '        run_deferred_resets();\n        gadget_clear_poll();\n        morpheus_pair_tick();\n        vTaskDelay(pdMS_TO_TICKS(1000));\n'))
sub("main/muse_glue.c", ("    .token_stored = config_is_provisioned,", "    .token_stored = config_setup_complete,"))
cm = (root / "main/CMakeLists.txt").read_text()
assert cm.count('"app.c"') == 1, "main/CMakeLists.txt"
(root / "main/CMakeLists.txt").write_text(cm.replace('"app.c"', '"app.c" "morpheus_pair.c"'))

# What the screen says. Both the text and the translations keyed by it change together.
WORDS = [("Open Muse app", "Open Morph"), ("Muse app", "Morph app"), ("Can't reach Muse", "Can't reach Morpheus"), ("CAN'T REACH MUSE", "CAN'T REACH MORPHEUS"),
         ("Set up Muse first", "Open Morph first"), ("Set up Muse", "Open Morph"), ("Connecting to Muse", "Connecting to Morph"),
         ("Note sent, waiting for Muse", "Sent, waiting for Morpheus"), ("Muse has an answer", "Morpheus has an answer"),
         ("Turn Muse off?", "Turn Morpheus off?"), ("Pair with Muse", "Pair with Morph"), ("MuseGadget-", "Morpheus-")]
n = 0
for p in (root / "components/muse").glob("*.c"):
    s = p.read_text(encoding="utf-8")
    new = re.sub(r'"(?:[^"\\\n]|\\.)*"', lambda m: __import__("functools").reduce(lambda t, w: t.replace(*w), WORDS, m.group(0)), s)
    n += new != s
    p.write_text(new, encoding="utf-8")
assert n >= 5, f"only {n} files had words to change"
# No SDK token is used, so the home screen never asks for one (it did in place of the date, once a phone was connected).
sub("components/muse/muse_home.c", ("    bool no_sdk_token = !muse_link_sdk_token();\n", "    const bool no_sdk_token = false;\n"))
# The strip of "MuseGadget-" from the name compares 11 characters; "Morpheus-" is 9.
sub("components/muse/muse_home.c", ('if (!strncmp(name, "Morpheus-", 11)) name += 11;', 'if (!strncmp(name, "Morpheus-", 9)) name += 9;'))
