/* Read-only live activity, independent of expensive backlog snapshot refreshes. */
(() => {
  const node = id => document.getElementById(id);
  let paused = false, connected = false, signature = '', last = null;
  const element = (tag, text, className) => {
    const value = document.createElement(tag);
    value.textContent = text;
    if (className) value.className = className;
    return value;
  };
  const time = seconds => new Date(seconds * 1000).toLocaleTimeString();
  function render(data) {
    last = data;
    window.dispatchEvent(new CustomEvent("harness-activity", {detail:data}));
    node('live-state').textContent = !data.available ? 'No harness activity recorded for this project.' :
      data.catching_up ? 'Loading recorded activity…' : data.status === 'Waiting for ready work' ? 'No eligible work selected; waiting for the next check' : data.status === 'Paused' ? 'Dispatch paused; current agents may finish' : data.status;
    freshness();
    const key = JSON.stringify([data.agents, data.events]);
    if (key === signature) return;
    signature = key;
    node('live-agents').replaceChildren(...(data.agents || []).map(agent => {
      const card = element('div', '', 'live-agent');
      card.append(element('strong', `${agent.role}: ${data.heartbeat ? 'active at last heartbeat' : 'last recorded as working'}`));
      if (agent.item) card.append(element('span', agent.item.replaceAll('-', ' ')));
      return card;
    }));
    node('live-events').replaceChildren(...(data.events || []).map(event => {
      const row = element('li', '', 'live-event');
      row.append(element('span', `${event.time ? time(event.time) : ''}${event.role ? ' · ' + event.role : ''}`, 'live-event-meta'));
      if (event.item) row.append(element('strong', event.item.replaceAll('-', ' ')));
      row.append(element('p', event.text));
      return row;
    }));
    if (!(data.events || []).length) node('live-events').append(element('li', 'No progress messages yet.'));
  }
  let stream = null;
  function connect() {
    if (stream) stream.close();
    stream = null;
    if (paused || document.hidden) return;
    stream = new EventSource('/api/live/events');
    stream.onmessage = event => { connected = true; render(JSON.parse(event.data)); };
    const unavailable = () => {
      connected = false;
      window.dispatchEvent(new Event("harness-disconnected"));
      node('live-state').textContent = 'Live connection unavailable';
      node('live-freshness').textContent = 'Displayed activity may be stale. Reconnecting automatically.';
    };
    stream.onerror = unavailable;
    stream.addEventListener('monitor-error', unavailable);
  }
  node('live-toggle').addEventListener('click', () => {
    paused = !paused;
    node('live-toggle').textContent = paused ? 'Resume updates' : 'Pause updates';
    connect();
    if (paused) window.dispatchEvent(new Event("harness-disconnected"));
    if (paused) node('live-freshness').textContent = 'Display updates paused. Harness execution continues.';
  });
  document.addEventListener('visibilitychange', connect);
  function freshness() {
    if (!last || paused) return;
    if (!connected) return;
    let message;
    if (!last.available) message = 'Activity will appear when a project-local harness starts.';
    else if (last.status === 'Stopped') message = 'Harness shutdown recorded. Waiting for another run.';
    else if (last.heartbeat) {
      const age = Math.max(0, Date.now() / 1000 - last.heartbeat);
      message = age > 3 * last.heartbeat_interval
        ? `Heartbeat overdue · last received ${time(last.heartbeat)}. Harness may have stopped or stalled.`
        : `Harness heartbeat current · received ${time(last.heartbeat)}.`;
    } else message = `Last activity ${last.last_activity ? time(last.last_activity) : 'not recorded'} · This run has no heartbeat; process health is not confirmed.`;
    node('live-freshness').textContent = message;
  }
  // Local deadline timer detects missing heartbeats; no network or file polling.
  setInterval(freshness, 1000);
  connect();
})();
