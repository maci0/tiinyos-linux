"""Run with PYTHONPATH set to the exported package in the Pocket runtime."""

import argparse
import time
from pathlib import Path

import torch
from run import Runtime, generate


@torch.inference_mode()
def check(root: Path, varied=False, resident_int8=False, context=4096, positions=4096):
    if positions > context or positions < 5:
        raise ValueError("Test length must fit the chosen cache")
    prompt_size = positions - 4
    started = time.monotonic()
    runtime = Runtime(root, resident_int8=resident_int8, context=context)
    print("Loaded in", round(time.monotonic() - started, 1), "seconds", flush=True)
    tokenizer = runtime.tokenizer
    assert tokenizer is not None

    def encode(filler):
        prompt = (
            "Remember the code word LEMON. Ignore the following filler."
            + filler
            + "\nWhat was the code word? Answer in uppercase only."
        )
        return tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}],
            add_generation_prompt=True,
            enable_thinking=False,
            return_tensors="pt",
            return_dict=False,
        )

    question = "What is 17 plus 25? Reply with only the number."
    before = generate(runtime, question, 8)
    print("Short prompt:", before, flush=True)
    assert "42" in before
    filler = ""
    if varied:
        words = [tokenizer.decode([i]) for i in range(30000)]
        filler = "".join(
            [
                w
                for w in words
                if isinstance(w, str)
                and w.startswith(" ")
                and w[1:].isascii()
                and w[1:].isalpha()
            ][:4000]
        )
    remaining = prompt_size - encode(filler).shape[-1]
    assert remaining >= 0
    ids = encode(filler + " test" * remaining)
    print("Distinct tokens", ids.unique().numel(), flush=True)
    assert ids.shape == (1, prompt_size)
    if varied:
        assert ids.unique().numel() >= 4000
    started = time.monotonic()
    for _, attention, _, _ in runtime.layers:
        attention.reset(positions)

    def progress(module, inputs, result):
        if inputs[0].shape[1] > 1:
            print(
                "Prompt positions",
                module.position,
                round(time.monotonic() - started, 1),
                flush=True,
            )

    runtime.layers[-1][1].register_forward_hook(progress)
    token = runtime.step(ids, 0)
    answer = []
    for position in range(prompt_size, positions):
        answer.append(token.item())
        token = runtime.step(token, position)
    assert all(a.position == positions for _, a, _, _ in runtime.layers)
    reply = tokenizer.decode(answer, skip_special_tokens=True)
    assert isinstance(reply, str)
    print(
        positions,
        "positions",
        round(time.monotonic() - started, 1),
        "seconds",
        repr(reply),
        flush=True,
    )
    assert "LEMON" in reply.upper()
    assert generate(runtime, question, 8) == before
    print("Cache reset passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--varied", action="store_true")
    parser.add_argument("--resident-int8", action="store_true")
    parser.add_argument("--context", type=int, choices=(4096, 262144), default=4096)
    parser.add_argument("--positions", type=int)
    args = parser.parse_args()
    check(
        args.root,
        args.varied,
        args.resident_int8,
        args.context,
        args.context if args.positions is None else args.positions,
    )
