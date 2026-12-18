// Scratch (not for commit): DevTools protocol access to the VS Code window under test.
import * as fs from "node:fs";

interface Socket {
  onopen: (() => void) | null;
  onerror: ((event: unknown) => void) | null;
  onclose: (() => void) | null;
  onmessage: ((event: { data: unknown }) => void) | null;
  send(data: string): void;
  close(): void;
}
type SocketClass = new (url: string) => Socket;
interface Reply {
  id: number;
  result?: any;
  error?: { message: string };
}

export const WIDTH = 1600;
export const HEIGHT = 1000;

export class Cdp {
  private next = 0;
  private readonly waiting = new Map<number, (reply: Reply) => void>();
  private constructor(private readonly socket: Socket) {
    socket.onmessage = (event) => {
      const reply = JSON.parse(String(event.data)) as Reply;
      if (reply.id) {
        this.waiting.get(reply.id)?.(reply);
        this.waiting.delete(reply.id);
      }
    };
  }

  static port(file: string): string {
    return fs.readFileSync(file, "utf8").split("\n")[0].trim();
  }

  static async targets(port: string): Promise<{ type: string; url: string; webSocketDebuggerUrl: string; title: string }[]> {
    return (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()) as any;
  }

  static async connect(url: string): Promise<Cdp> {
    const WebSocket = (globalThis as { WebSocket?: SocketClass }).WebSocket!;
    const socket = new WebSocket(url);
    await new Promise<void>((resolve, reject) => {
      socket.onopen = () => resolve();
      socket.onerror = () => reject(new Error(`could not connect to ${url}`));
    });
    return new Cdp(socket);
  }

  static async workbench(file: string): Promise<Cdp> {
    const pages = await Cdp.targets(Cdp.port(file));
    const page = pages.find((p) => p.type === "page" && p.url.includes("workbench"));
    if (!page) throw new Error("no workbench page");
    const cdp = await Cdp.connect(page.webSocketDebuggerUrl);
    await cdp.call("Emulation.setDeviceMetricsOverride", { width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: false });
    return cdp;
  }

  call(method: string, params: object = {}): Promise<any> {
    const id = ++this.next;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.waiting.delete(id);
        reject(new Error(`${method}: no answer`));
      }, 15_000);
      this.waiting.set(id, (reply) => {
        clearTimeout(timer);
        if (reply.error) reject(new Error(`${method}: ${reply.error.message}`));
        else resolve(reply.result);
      });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }

  async eval<T = unknown>(expression: string): Promise<T> {
    const r = await this.call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(`eval: ${JSON.stringify(r.exceptionDetails).slice(0, 400)}`);
    return r.result?.value as T;
  }

  async rect(selector: string): Promise<{ left: number; right: number; top: number; bottom: number; width: number; height: number } | null> {
    return JSON.parse(
      (await this.eval<string>(`JSON.stringify(document.querySelector(${JSON.stringify(selector)})?.getBoundingClientRect() ?? null)`)) ?? "null",
    );
  }

  async drag(x: number, y: number, toX: number, toY: number): Promise<void> {
    const mouse = (type: string, ax: number, ay: number, buttons: number) =>
      this.call("Input.dispatchMouseEvent", { type, x: ax, y: ay, button: "left", buttons, clickCount: 1 });
    await mouse("mouseMoved", x, y, 0);
    await mouse("mousePressed", x, y, 1);
    for (let step = 1; step <= 10; step++) {
      await mouse("mouseMoved", x + ((toX - x) * step) / 10, y + ((toY - y) * step) / 10, 1);
    }
    await mouse("mouseReleased", toX, toY, 0);
    await mouse("mouseMoved", WIDTH - 5, HEIGHT / 2, 0);
  }

  async click(x: number, y: number): Promise<void> {
    const mouse = (type: string, buttons: number) => this.call("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons, clickCount: 1 });
    await mouse("mouseMoved", 0);
    await mouse("mousePressed", 1);
    await mouse("mouseReleased", 0);
  }

  async move(x: number, y: number): Promise<void> {
    await this.call("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none", buttons: 0 });
  }

  async take(file: string): Promise<void> {
    const r = await this.call("Page.captureScreenshot", { format: "png" });
    fs.writeFileSync(file, Buffer.from(r.data, "base64"));
  }

  close(): void {
    this.socket.close();
  }
}
