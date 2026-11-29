"""Minimal OpenAI-compatible chat endpoint for a local Hugging Face model (AR037).

    python scripts/llm_server.py --model path/to/Qwen3-1.7B --port 8650

Serves ``POST /v1/chat/completions`` so the LLM executor can be pointed at this,
vLLM, Ollama or any hosted API by changing one URL.  Requests are serialised;
Qwen3 "thinking" is switched off.  Runs where torch + transformers exist and
is deliberately kept out of the ``step_rl`` package.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, default=8650)
    parser.add_argument("--threads", type=int, default=0)
    args = parser.parse_args()
    if args.threads:
        torch.set_num_threads(args.threads)

    tokenizer = AutoTokenizer.from_pretrained(args.model)
    # Loading straight to float32 crashes on this platform; converting after load does not.
    model = AutoModelForCausalLM.from_pretrained(args.model, torch_dtype=torch.bfloat16).to(torch.float32)
    model.eval()
    lock = threading.Lock()
    stats = {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "seconds": 0.0}

    def complete(body: dict) -> dict:
        try:
            text = tokenizer.apply_chat_template(body["messages"], tokenize=False, add_generation_prompt=True,
                                                 enable_thinking=False)
        except TypeError:
            text = tokenizer.apply_chat_template(body["messages"], tokenize=False, add_generation_prompt=True)
        inputs = tokenizer(text, return_tensors="pt")
        temperature = float(body.get("temperature", 0.7))
        options = {"max_new_tokens": int(body.get("max_tokens", 160)), "do_sample": temperature > 0}
        if temperature > 0:
            options.update(temperature=temperature, top_p=float(body.get("top_p", 0.8)))
        with lock:
            torch.manual_seed(int(body.get("seed", 0)))
            started = time.perf_counter()
            with torch.no_grad():
                output = model.generate(**inputs, **options)
            seconds = time.perf_counter() - started
        new = output[0, inputs.input_ids.shape[1]:]
        reply = tokenizer.decode(new, skip_special_tokens=True)
        usage = {"prompt_tokens": int(inputs.input_ids.shape[1]), "completion_tokens": int(new.shape[0])}
        stats["requests"] += 1
        stats["prompt_tokens"] += usage["prompt_tokens"]
        stats["completion_tokens"] += usage["completion_tokens"]
        stats["seconds"] += seconds
        return {"object": "chat.completion", "model": args.model, "usage": usage,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": reply},
                             "finish_reason": "stop"}], "seconds": round(seconds, 2)}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._send(200, {"model": args.model, **stats})

        def do_POST(self) -> None:  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            try:
                self._send(200, complete(body))
            except Exception as exc:  # report, keep serving
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

        def log_message(self, *args) -> None:
            pass

    print(f"serving {args.model} on http://127.0.0.1:{args.port}/v1/chat/completions", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
