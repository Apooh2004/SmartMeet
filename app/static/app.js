const state = {
  conversationId: null,
  appointments: new Map(),
  accessToken: null
};

const $ = (id) => document.getElementById(id);

function authHeaders() {
  const headers = {"Content-Type": "application/json"};
  if (state.accessToken) {
    headers["Authorization"] = `Bearer ${state.accessToken}`;
  }
  return headers;
}

function show(value) {
  $("output").textContent = typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

async function api(path, options = {}) {
  const response = await fetch(path, {...options, headers: {...authHeaders(), ...(options.headers || {})}});
  const text = await response.text();
  let body;
  try {
    body = text ? JSON.parse(text) : {};
  } catch (_) {
    body = {raw: text};
  }
  const displayBody = {...body};
  if ("access_token" in displayBody) displayBody.access_token = "[redacted]";
  show({status: response.status, path, body: displayBody});
  if (!response.ok) {
    throw new Error(body.detail?.message || body.detail || `Request failed (${response.status})`);
  }
  return body;
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}

function parseIds(value) {
  return value.split(",").map((item) => Number(item.trim())).filter((n) => Number.isInteger(n) && n > 0);
}

function tomorrow() {
  const date = new Date();
  date.setDate(date.getDate() + 1);
  return date.toISOString().slice(0, 10);
}

function setStatus(id, value, isHealthy) {
  const node = $(id);
  node.textContent = value;
  node.className = isHealthy ? "status-value online" : "status-value offline";
}

async function checkHealth() {
  try {
    const response = await fetch("/health");
    const body = await response.json();
    const apiOnline = response.ok && body.status === "ok";
    $("health").textContent = apiOnline ? "API healthy" : "API degraded";
    $("health").className = `pill ${apiOnline ? "ok" : "bad"}`;
    setStatus("apiStatus", apiOnline ? "Online" : "Degraded", apiOnline);
    setStatus("databaseStatus", body.database?.status || "Unknown", body.database?.status === "online");
    setStatus("agentStatus", body.agent?.status || "Unknown", body.agent?.status === "online");
    setStatus("mcpStatus", body.mcp?.status || "Unknown", body.mcp?.status === "local" || body.mcp?.status === "online");
  } catch (_) {
    $("health").textContent = "API offline";
    $("health").className = "pill bad";
    setStatus("apiStatus", "Offline", false);
    setStatus("databaseStatus", "Unknown", false);
    setStatus("agentStatus", "Unknown", false);
    setStatus("mcpStatus", "Unknown", false);
  }
}

async function register() {
  await api("/api/auth/register", {
    method: "POST",
    body: JSON.stringify({
      name: $("regName").value.trim(),
      email: $("regEmail").value.trim(),
      password: $("regPassword").value
    })
  });
  await login();
}

async function login() {
  const result = await api("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({email: $("regEmail").value.trim(), password: $("regPassword").value})
  });
  state.accessToken = result.access_token;
  $("authStatus").textContent = "Signed in";
  $("regPassword").value = "";
}

async function book() {
  const result = await api("/api/appointments", {
    method: "POST",
    headers: $("apptIdem").value.trim() ? {"Idempotency-Key": $("apptIdem").value.trim()} : {},
    body: JSON.stringify({
      title: $("apptTitle").value.trim(),
      date: $("apptDate").value,
      start_time: $("apptStart").value,
      end_time: $("apptEnd").value,
      timezone: $("apptTz").value.trim() || "UTC",
      participant_ids: parseIds($("apptParticipants").value)
    })
  });
  await listAppointments();
  return result;
}

async function listAppointments() {
  const result = await api("/api/appointments");
  const items = result.items || [];
  state.appointments = new Map(items.map((appointment) => [appointment.id, appointment]));
  $("appointmentList").innerHTML = items.length
    ? items.map((a) => `
        <article class="item">
          <strong>#${a.id} ${esc(a.title)}</strong>
          <span class="tag ${a.status}">${esc(a.status)}</span>
          <div>${esc(a.start_datetime)} → ${esc(a.end_datetime)} (${esc(a.timezone)})</div>
          <div>Participants: ${a.participants.map((p) => `${esc(p.name || "User")} (ID ${p.user_id})`).join(", ")}</div>
          <div class="row">
            <button data-action="cancel" data-id="${a.id}">Cancel</button>
            <button data-action="reschedule" data-id="${a.id}">Reschedule</button>
            <button data-action="add" data-id="${a.id}">Add participant</button>
            <button data-action="remove" data-id="${a.id}">Remove participant</button>
          </div>
        </article>`).join("")
    : "No appointments found.";
}

async function cancelAppointment(id) {
  return api(`/api/appointments/${id}`, {method: "DELETE"});
}

function appointmentLocalDateTime(appointment, value) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: appointment.timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23"
  }).formatToParts(new Date(value));
  const fields = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return {
    date: `${fields.year}-${fields.month}-${fields.day}`,
    time: `${fields.hour}:${fields.minute}`
  };
}

async function rescheduleAppointment(id, appointment) {
  const start = appointmentLocalDateTime(appointment, appointment.start_datetime);
  const end = appointmentLocalDateTime(appointment, appointment.end_datetime);
  const date = prompt("New date (YYYY-MM-DD):", start.date);
  if (!date) return;
  const start_time = prompt("New start time (HH:MM):", start.time);
  const end_time = prompt("New end time (HH:MM):", end.time);
  if (!start_time || !end_time) return;
  return api(`/api/appointments/${id}`, {
    method: "PATCH",
    body: JSON.stringify({date, start_time, end_time, timezone: appointment.timezone})
  });
}

async function addParticipant(id) {
  const users = await api("/api/users");
  const appointment = state.appointments.get(id);
  const existingIds = new Set(appointment.participants.map((participant) => participant.user_id));
  const choices = users
    .filter((user) => !existingIds.has(user.id))
    .map((user) => `${user.id}: ${user.name} (${user.email})`)
    .join("\n");
  if (!choices) throw new Error("There are no other users to add.");
  const input = prompt(`Enter a participant user ID:\n${choices}`);
  if (input === null || !input.trim()) return;
  const participant_id = Number(input);
  if (!Number.isInteger(participant_id) || participant_id < 1) {
    throw new Error("Enter a valid participant user ID.");
  }
  return api(`/api/appointments/${id}/participants`, {method: "POST", body: JSON.stringify({participant_id})});
}

async function removeParticipant(id, appointment) {
  const choices = appointment.participants
    .filter((participant) => participant.user_id !== appointment.organizer_id)
    .map((participant) => `${participant.user_id}: ${participant.name || "User"}`)
    .join("\n");
  if (!choices) throw new Error("There are no removable participants.");
  const input = prompt(`Enter the participant user ID to remove:\n${choices}`);
  if (input === null || !input.trim()) return;
  const participant_id = Number(input);
  if (!Number.isInteger(participant_id) || participant_id < 1) {
    throw new Error("Enter a valid participant user ID.");
  }
  return api(`/api/appointments/${id}/participants/${participant_id}`, {method: "DELETE"});
}

async function newConversation() {
  const result = await api("/api/conversations", {method: "POST"});
  state.conversationId = result.id;
  $("conversationId").value = result.id;
  $("chat").innerHTML = "";
}

function appendChat(role, content) {
  const node = document.createElement("div");
  const normalizedRole = role === "assistant" ? "assistant" : "user";
  node.className = `bubble ${normalizedRole}`;

  const sender = document.createElement("strong");
  sender.className = "bubble-label";
  sender.textContent = normalizedRole === "assistant" ? "SmartMeet AI" : "You";

  const message = document.createElement("div");
  message.textContent = content;

  node.append(sender, message);
  $("chat").appendChild(node);
  $("chat").scrollTop = $("chat").scrollHeight;
}

async function loadChat() {
  const id = Number($("conversationId").value);
  if (!id) return;
  state.conversationId = id;
  const result = await api(`/api/conversations/${id}`);
  $("chat").innerHTML = "";
  result.messages.forEach((m) => appendChat(m.role, m.content));
}

async function sendChat() {
  if (!state.conversationId) {
    const id = Number($("conversationId").value);
    if (id) {
      await loadChat();
    } else {
      await newConversation();
    }
  }
  const content = $("chatInput").value.trim();
  if (!content) return;
  appendChat("user", content);
  $("chatInput").value = "";
  const result = await api(`/api/conversations/${state.conversationId}/messages`, {
    method: "POST",
    body: JSON.stringify({content})
  });
  appendChat("assistant", result.reply);
}

async function loadLogs() {
  const result = await api("/api/logs?limit=20");
  const render = (title, rows) => {
    const heading = `<h3>${esc(title)}</h3>`;
    const items = rows.map((r) => {
      const action = esc(r.action || r.tool_name);
      const status = esc(r.execution_status || r.resource_type);
      const date = esc(r.created_at);
      const detail = esc(r.result_summary || r.new_state || r.error_details || "");
      return `<article class="item"><strong>#${r.id} ${action}</strong><div>${status} · ${date}</div><small>${detail}</small></article>`;
    }).join("");
    return heading + (items || "None");
  };
  $("logs").innerHTML = render("Audit", result.audit) + render("Agent", result.agent);
}

$("registerBtn").addEventListener("click", register);
$("loginBtn").addEventListener("click", login);
$("bookBtn").addEventListener("click", book);
$("refreshBtn").addEventListener("click", listAppointments);
$("refreshLogsBtn").addEventListener("click", loadLogs);
$("newConversationBtn").addEventListener("click", newConversation);
$("sendBtn").addEventListener("click", sendChat);
$("conversationId").addEventListener("change", loadChat);
$("chatInput").addEventListener("keydown", (event) => {
  if (event.key === "Enter") sendChat();
});
$("appointmentList").addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const id = Number(button.dataset.id);
  const appointment = state.appointments.get(id);
  const actions = {
    cancel: cancelAppointment,
    reschedule: rescheduleAppointment,
    add: addParticipant,
    remove: removeParticipant
  };
  try {
    await actions[button.dataset.action](id, appointment);
    await listAppointments();
  } catch (error) {
    show(error instanceof Error ? error.message : String(error));
  }
});

$("apptDate").value = tomorrow();
checkHealth();
setInterval(checkHealth, 10000);
