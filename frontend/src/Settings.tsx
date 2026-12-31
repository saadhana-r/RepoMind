import { type FormEvent, useState } from "react";
import { api, type AiSettings } from "./api";
import { useApi } from "./hooks";
import { Problem } from "./ui";

const OFF = { id: "", name: "Search only", cost: "Free", privacy: "Questions return the matching code, without a written explanation." };

export default function Settings({ onSaved }: { onSaved(): void }) {
  const { data, error, reload } = useApi<AiSettings>("/settings");
  if (error) return <main className="page"><Problem text={error} /></main>;
  if (!data) return null;
  return <Form key={JSON.stringify(data)} settings={data} saved={() => { reload(); onSaved(); }} />;
}

function Form({ settings, saved }: { settings: AiSettings; saved(): void }) {
  const [id, setId] = useState(settings.provider);
  const [key, setKey] = useState("");
  const [model, setModel] = useState(settings.model);
  const [state, setState] = useState<{ busy?: boolean; error?: string; done?: boolean }>({});
  const provider = settings.providers.find((p) => p.id === id);

  function choose(next: string) {
    setId(next); setKey(""); setState({});
    setModel(next === settings.provider ? settings.model : settings.providers.find((p) => p.id === next)?.model ?? "");
  }

  async function run(request: Promise<unknown>, done: boolean) {
    setState({ busy: true });
    try { await request; setState({ done }); setKey(""); saved(); }
    catch (e) { setState({ error: (e as Error).message }); }
  }

  return (
    <main className="page settings">
      <h1>AI settings</h1>
      <p className="sub">Choose what writes the answers. Search, the map and code analysis always run on this computer.</p>
      <form onSubmit={(e: FormEvent) => { e.preventDefault(); run(api("/settings", "PUT", { provider: id, model, api_key: key }), true); }}>
        <fieldset>
          <legend>Answers written by</legend>
          {[OFF, ...settings.providers].map((p) => (
            <label key={p.id} className="option">
              <input type="radio" name="provider" checked={id === p.id} onChange={() => choose(p.id)} />
              <span><b>{p.name}</b> <small>{p.cost}</small><br /><span className="hint">{p.privacy}</span></span>
            </label>
          ))}
        </fieldset>
        {provider?.key_url && <div className="field">
          <label htmlFor="key">API key</label>
          <input id="key" type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off" spellCheck={false}
            required={!provider.ready} placeholder={provider.ready ? "Already set. Leave empty to keep it" : ""} />
          <p className="hint">
            <a href={provider.key_url} target="_blank" rel="noreferrer">Create a key at {new URL(provider.key_url).host}</a>. It is stored unencrypted in the database on this computer.
            {provider.saved_key && <> <button type="button" className="linkish" disabled={state.busy} onClick={() => run(api(`/settings/keys/${id}`, "DELETE"), false)}>Remove saved key</button></>}
          </p>
        </div>}
        {provider && <div className="field">
          <label htmlFor="model">Model</label>
          <input id="model" value={model} onChange={(e) => setModel(e.target.value)} placeholder={provider.model} spellCheck={false} autoComplete="off" />
        </div>}
        <p className="row"><button className="primary" disabled={state.busy}>{state.busy ? "Checking connection" : provider ? "Check and save" : "Save"}</button></p>
        {state.error && <Problem text={state.error} />}
      </form>
      {!state.busy && !state.error && <p role="status" className="hint">{settings.provider ? `In use: ${settings.providers.find((p) => p.id === settings.provider)!.name}, ${settings.model}.` : "In use: search only."}</p>}
    </main>
  );
}
