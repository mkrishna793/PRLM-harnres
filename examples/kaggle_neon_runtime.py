# %%
"""Private capability test for the Phase 18 hosted runner. No PLE content."""
import kaggle_benchmarks as kbench


# %%
@kbench.task(name="smater-neon-runtime-18")
def smater_neon_runtime(llm):
    import importlib.util
    import json
    import shutil
    import sys
    from pathlib import Path

    packages = ("numpy scipy sympy networkx pint IPython ezdxf ifcopenshell pymupdf "
                "trimesh z3 websockets openpyxl docx PIL yaml defusedxml harbor")
    model = getattr(llm, "model", None)
    matched = model in ("google/gemini-4-neon", "gemini-4-neon")
    info = {
        "python": sys.version.split()[0],
        "docker": bool(shutil.which("docker")),
        "packages": {name: importlib.util.find_spec(name) is not None for name in packages.split()},
        "neon_selected": matched,
        "neon_answer": False,
    }
    print("SMATER_HOST " + json.dumps(info, sort_keys=True))
    if matched:
        response = llm.prompt(
            "A 12 V DC source supplies 10 A. Return the power in watts as digits only.",
            extra_api_params={"max_tokens": 128},
        )
        info["neon_answer"] = str(response).strip() == "120"
    Path("smater-runtime.json").write_text(json.dumps(info, sort_keys=True))
    print("SMATER_NEON " + json.dumps(info["neon_answer"]))
    kbench.assertions.assert_true(info["neon_answer"], expectation="Neon returns the power in watts")


# %%
smater_neon_runtime.run(llm=kbench.llm)
