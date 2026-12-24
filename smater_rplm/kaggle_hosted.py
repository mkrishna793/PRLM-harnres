"""Single-file Kaggle Benchmarks task generation. Never embeds project data."""
import ast
import inspect
import json
from pathlib import Path

from .runtime import Runtime, Reply, Plan, Task


class HostedNeon:
    """Use only the actor assigned by Kaggle. One fresh context for each call."""
    def __init__(self, sdk, llm, *, max_calls, max_output, max_bytes):
        if getattr(llm, "model", None) not in ("google/gemini-4-neon", "gemini-4-neon"):
            raise ValueError("Kaggle did not select Neon")
        if any(type(v) is not int or v < 1 for v in (max_calls, max_output, max_bytes)):
            raise ValueError("positive bounds required")
        self.sdk, self.llm = sdk, llm
        self.remaining, self.output, self.limit = max_calls, max_output, max_bytes

    def __call__(self, role, messages, max_tokens, *, media=()):
        if self.remaining <= 0:
            raise RuntimeError("Neon call budget exhausted")
        if (role not in ("solver", "judge") or type(max_tokens) is not int or
                not 1 <= max_tokens <= self.output or not isinstance(messages, list) or not messages):
            raise ValueError("invalid role or output budget")
        if any(not isinstance(m, dict) or m.get("role") not in ("user", "system", "assistant")
               or not isinstance(m.get("content"), str) for m in messages):
            raise ValueError("text-only messages required")
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        body = [m for m in messages if m["role"] != "system"]
        if not body or body[-1]["role"] != "user":
            raise ValueError("expected a user turn")
        prompt = body[0]["content"] if len(body) == 1 else json.dumps(body, ensure_ascii=False)
        if len(prompt.encode()) + len(system.encode()) + sum(len(s) for _, s in media) > self.limit:
            raise ValueError("context limit")
        self.remaining -= 1
        with self.sdk.chats.new(name=role, system_instructions=system or None):
            if media:
                from kaggle_benchmarks.content_types.images import from_base64
                for kind, payload in media:
                    self.sdk.user.send(from_base64(payload, format=kind))
            result = self.llm.prompt(prompt, extra_api_params={"max_tokens": max_tokens})
        if not isinstance(result, str):
            raise ValueError("expected text")
        return result.strip()


def exercise(sdk, llm):
    """Test scheduler, context, budgets, model roles and independent arithmetic on synthetic data."""
    import tempfile
    if getattr(llm, "model", None) not in ("google/gemini-4-neon", "gemini-4-neon"):
        return {"status": "SKIPPED", "passed": False}
    ask = HostedNeon(sdk, llm, max_calls=2, max_output=2048, max_bytes=2048)
    problem = "A 12 V DC source supplies 10 A. What is its output power in watts?"

    def model(text, maximum):
        # Runtime context is counted in bytes. Billing comes from the downloaded Kaggle receipt.
        packet = json.loads(text)["frame"]
        role = packet["inputs"]["role"]
        if role == "solver":
            prompt = problem + " Answer in digits only."
        else:
            prompt = problem + " Assess this proposed wattage: " + json.dumps(packet["inputs"]["watts"])
            prompt += ". Return only PASS if correct or FAIL otherwise."
        value = ask(role, [{"role": "user", "content": prompt}], maximum)
        return Reply({"value": value[:64]}, len(text.encode()) + maximum, 0)

    with tempfile.TemporaryDirectory() as work:
        engine = Runtime(work, model=model, model_id="google/gemini-4-neon",
                         limits={"calls": 2, "tokens": 16384, "cost_micros": 0},
                         max_call_micros=0, output_limit=2048)

        @engine.operation("reason", reasoning=True)
        def reason(frame):
            return frame.answer

        @engine.operation("check", children=("reason",))
        def check(frame):
            if not frame.children:
                return Plan([Task("reason", {"role":"solver", "question": problem})])
            watts = frame.children[0]["result"]["value"]
            if len(frame.children) == 1:
                return Plan([Task("reason", {"role":"judge", "watts": watts})])
            verdict = frame.children[1]["result"]["value"]
            return {"passed": watts == str(12 * 10) and verdict == "PASS"}

        result = engine.run(Task("check", {}), time_limit=300)
        return {"status": result["status"], "passed": bool((result["result"] or {}).get("passed")),
                "calls": 2 - ask.remaining}


def smoke_source():
    """Assemble the actual standard-library Smater core for a single-file hosted task."""
    modules = ("db", "budget", "memory", "context", "scheduler", "projection", "runtime")
    parts = ["# %%", "import kaggle_benchmarks as kbench"]
    for name in modules:
        source = Path(__file__).with_name(name + ".py").read_text()
        tree = ast.parse(source)
        # The notebook shares one namespace. Only elide imports in this fixed dependency set.
        class Inline(ast.NodeTransformer):
            def visit_ImportFrom(self, stmt):
                if not stmt.level:
                    return stmt
                if stmt.module not in modules or stmt.level != 1 or any(x.asname for x in stmt.names):
                    raise ValueError("unexpected Smater dependency")
                return None
        tree = Inline().visit(tree)
        parts.append(ast.unparse(tree))
    parts.extend([inspect.getsource(HostedNeon), inspect.getsource(exercise), '''
# %%
@kbench.task(name="smater-neon-runtime-18")
def smater_neon_core(llm):
    info = exercise(kbench, llm)
    Path("smater-health.json").write_text(json.dumps(info))
    kbench.assertions.assert_true(info["passed"], expectation="Neon solver, separate review and watts agree")

# %%
smater_neon_core.run(llm=kbench.llm)
'''])
    return "\n".join(parts)
