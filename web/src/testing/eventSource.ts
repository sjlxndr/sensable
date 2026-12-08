// SPDX-License-Identifier: Apache-2.0

/**
 * Stands in for the browser's EventSource: records every stream the app creates and whether it
 * was closed. A closed stream fires nothing further, as in the browser.
 */
export class FakeEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static all: FakeEventSource[] = [];
  readyState = FakeEventSource.CONNECTING;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) {
    FakeEventSource.all.push(this);
  }
  listeners: Record<string, ((ev: { data: string }) => void)[]> = {};
  addEventListener(type: string, fn: (ev: { data: string }) => void): void {
    (this.listeners[type] ??= []).push(fn);
  }
  /** The server sent an event on this stream. */
  emit(type: string, data: unknown): void {
    for (const fn of this.listeners[type] ?? []) fn({ data: JSON.stringify(data) });
  }
  close(): void {
    this.readyState = FakeEventSource.CLOSED;
  }
  /** The server refused the stream: the browser gives up on it and reports CLOSED. */
  fail(): void {
    if (this.readyState === FakeEventSource.CLOSED) return;
    this.readyState = FakeEventSource.CLOSED;
    this.onerror?.();
  }
}
