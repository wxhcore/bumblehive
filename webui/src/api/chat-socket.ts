import { desktopToken } from "./desktop";
import { WS_URL } from "./config";
import { createMessageId } from "../lib/chat-events";
import type { ApprovalMode, ChatFrame } from "../types/api";

interface SocketCallbacks<Frame> {
  onFrame: (frame: Frame) => void | Promise<void>;
  onDisconnect: () => void;
}

export class ServerSocket<Frame extends { type: string }> {
  protected socket: WebSocket | null = null;
  private connectPromise: Promise<void> | null = null;
  private closedByClient = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private dispatch = Promise.resolve();

  constructor(
    private readonly path: string,
    private readonly callbacks: SocketCallbacks<Frame>,
  ) {}

  get connected(): boolean {
    return this.socket?.readyState === WebSocket.OPEN;
  }

  connect(): Promise<void> {
    if (this.connectPromise) return this.connectPromise;
    if (this.connected) return Promise.resolve();

    this.closedByClient = false;
    const handshake = typeof window !== "undefined" && window.__TAURI_INTERNALS__
      ? desktopToken().then(token => this.open(token))
      : this.open(null);
    this.connectPromise = handshake.catch(error => {
      this.connectPromise = null;
      if (!this.closedByClient && !this.reconnectTimer) this.retry();
      throw error;
    });
    return this.connectPromise;
  }

  private retry() {
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (!this.closedByClient) void this.connect().catch(() => undefined);
    }, 1000);
  }

  private open(token: string | null): Promise<void> {
    return new Promise((resolve, reject) => {
      if (this.closedByClient) return reject(new Error("聊天服务连接已关闭"));
      const socket = new WebSocket(
        WS_URL + this.path,
        token ? ["bumblehive", token] : [],
      );
      let ready = false;
      this.socket = socket;

      socket.onmessage = (event) => {
        let frame: Frame;
        try {
          frame = JSON.parse(String(event.data)) as Frame;
        } catch {
          reject(new Error("服务端返回了无效消息"));
          socket.close();
          return;
        }

        this.dispatch = this.dispatch
          .then(async () => {
            await this.callbacks.onFrame(frame);
            if (frame.type === "ready") {
              ready = true;
              resolve();
            }
          })
          .catch(reject);
      };

      socket.onerror = () => {
        if (!ready) reject(new Error("无法连接聊天服务"));
      };

      socket.onclose = () => {
        this.socket = null;
        this.connectPromise = null;
        if (!ready) reject(new Error("聊天服务连接已关闭"));
        if (!this.closedByClient) {
          this.callbacks.onDisconnect();
          if (!this.reconnectTimer) this.retry();
        }
      };
    });
  }

  whenSynced(): Promise<void> {
    return this.dispatch;
  }

  close(): void {
    this.closedByClient = true;
    if (this.reconnectTimer !== null) clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    this.socket?.close();
    this.socket = null;
    this.connectPromise = null;
  }
}

export class ChatSocket extends ServerSocket<ChatFrame> {
  constructor(sessionId: string, callbacks: SocketCallbacks<ChatFrame>) {
    super(`/ws/v1/chat/${encodeURIComponent(sessionId)}`, callbacks);
  }

  send(
    content: string,
    workspace: string | null,
    approvalMode: ApprovalMode,
    messageId: string = createMessageId(),
  ): void {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      throw new Error("聊天服务尚未连接");
    }
    this.socket.send(
      JSON.stringify({
        type: "message",
        message_id: messageId,
        content,
        approval_mode: approvalMode,
        ...(workspace?.trim()
          ? { config: { runtime: { workspace: workspace.trim() } } }
          : {}),
      }),
    );
  }

  updatePending(type: "steer" | "remove_pending", messageId: string): void {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      throw new Error("聊天服务尚未连接");
    }
    this.socket.send(JSON.stringify({ type, message_id: messageId }));
  }

  decideApproval(approvalId: string, approved: boolean): void {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      throw new Error("聊天服务尚未连接");
    }
    this.socket.send(JSON.stringify({
      type: "approval_decision",
      approval_id: approvalId,
      approved,
    }));
  }

  answerQuestion(taskId: string, answer?: string): void {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      throw new Error("聊天服务尚未连接");
    }
    this.socket.send(JSON.stringify({
      type: answer === undefined ? "question_skip" : "question_answer",
      task_id: taskId,
      answer,
    }));
  }

  cancel(): void {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      throw new Error("聊天服务尚未连接");
    }
    this.socket.send(JSON.stringify({ type: "cancel" }));
  }

}
