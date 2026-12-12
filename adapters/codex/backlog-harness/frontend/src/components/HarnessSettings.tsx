import { useRef, useState } from "react";

export function HarnessSettings() {
  const dialog = useRef<HTMLDialogElement>(null);
  const [setting, setSetting] = useState<{visible: boolean; editable: boolean} | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function sync(value?: boolean) {
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/harness/chat-history", value === undefined ? {} : {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(value)
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      setSetting(data);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not access harness settings.");
    } finally {
      setBusy(false);
    }
  }

  return <>
    <button type="button" title="Harness settings" aria-label="Harness settings" aria-haspopup="dialog"
      onClick={() => { dialog.current?.showModal(); setSetting(null); void sync(); }} disabled={busy && !dialog.current?.open}>⚙</button>
    <dialog className="harness-settings" ref={dialog} aria-labelledby="harness-settings-title">
      <h2 id="harness-settings-title">Harness settings</h2>
      <label><input type="checkbox" checked={setting?.visible ?? false}
        disabled={busy || !setting?.editable} onChange={e => void sync(e.target.checked)} />
        <span>Show backlog scans in chat history</span></label>
      <p>Applies to Find ready work and Reconcile lifecycle.</p>
      {setting && !setting.editable && <p>This dashboard is read only.</p>}
      {busy && <p role="status">{setting ? "Saving…" : "Loading…"}</p>}
      {error && <p role="alert">{error}</p>}
      <button type="button" onClick={() => dialog.current?.close()}>Close</button>
    </dialog>
  </>;
}
