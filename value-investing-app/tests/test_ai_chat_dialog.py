from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

import app.ui as ui


class PendingChatWorker(QObject):
    complete = Signal(str, str)
    finished = Signal()

    def __init__(self, provider, api_key, endpoint, model, messages, parent=None):
        super().__init__(parent)
        self.messages = messages
        self.running = False

    def start(self) -> None:
        self.running = True

    def isRunning(self) -> bool:
        return self.running


def test_chat_accepts_follow_up_while_previous_worker_is_finishing(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    parent.ai_chat_workers = []
    parent._ai_chat_worker_finished = lambda worker: parent.ai_chat_workers.remove(worker)
    monkeypatch.setattr(ui, "AIChatWorker", PendingChatWorker)
    dialog = ui.AIChatDialog(
        parent, "ollama", "", "http://localhost:11434/api/chat", "llama3.2", "TCS research context"
    )

    dialog.question.setText("First question")
    dialog.send_question()
    first_worker = parent.ai_chat_workers[0]
    dialog.response_received("First answer", "")

    dialog.question.setText("Follow-up question")
    dialog.send_question()

    assert len(parent.ai_chat_workers) == 2
    second_worker = parent.ai_chat_workers[1]
    assert second_worker.messages[-3:] == [
        {"role": "user", "content": "First question"},
        {"role": "assistant", "content": "First answer"},
        {"role": "user", "content": "Follow-up question"},
    ]
    assert first_worker.isRunning()

    dialog.close()
    parent.close()
    del app
