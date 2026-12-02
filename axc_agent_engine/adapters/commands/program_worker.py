"""Python worker using pipe RPC; not an OS sandbox. 使用管道 RPC 的 Python 工作进程，不提供系统沙箱。"""

import codecs
import contextlib
import json
import os
import sys
import threading

assert sys.__stdout__ is not None and sys.__stdin__ is not None
PROTOCOL_OUT = os.fdopen(os.dup(sys.__stdout__.fileno()), "w", encoding="utf-8")
PROTOCOL_IN = sys.__stdin__
OUTPUT_LOCK = threading.Lock()


def emit(value: dict) -> None:
	with OUTPUT_LOCK:
		PROTOCOL_OUT.write(json.dumps(value, ensure_ascii=True) + "\n")
		PROTOCOL_OUT.flush()


def forward_output(descriptor: int) -> None:
	decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
	with os.fdopen(descriptor, "rb", buffering=0) as stream:
		while chunk := stream.read(4096):
			emit({"output": decoder.decode(chunk)})
		emit({"output": decoder.decode(b"", final=True)})


@contextlib.contextmanager
def capture_output():
	# Capture fd writes as well as Python prints without mixing RPC frames. 捕获文件描述符输出和 Python 打印，隔离 RPC 帧。
	reader, writer = os.pipe()
	os.dup2(writer, 1)
	os.close(writer)
	thread = threading.Thread(target=forward_output, args=(reader,), daemon=True)
	thread.start()
	try:
		yield
	finally:
		sys.stdout.flush()
		os.dup2(PROTOCOL_OUT.fileno(), 1)
		thread.join()


class Tools:
	def __init__(self) -> None:
		self._lock = threading.Lock()

	def call(self, name: str, **arguments):
		return self.batch([{"name": name, "arguments": arguments}])[0]

	def batch(self, calls: list[dict]) -> list[dict]:
		with self._lock:
			emit({"calls": calls})
			response = json.loads(PROTOCOL_IN.readline())
			return response["results"]


if __name__ == "__main__":
	request = json.loads(PROTOCOL_IN.readline())
	with capture_output():
		# The host explicitly selects this subprocess interpreter. 宿主显式选择此子进程解释器。
		exec(compile(request["code"], "<agent-program>", "exec"), {"tools": Tools(), "__name__": "__main__"})  # noqa: S102
