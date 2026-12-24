/* Admin → Logs (admin_logs.html): the last 500 lines of today's server log. */

function todayFilename() {
    const d = new Date();
    const pad = n => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}.txt`;
}

async function loadTodayLog() {
    const content = document.getElementById("logContent");
    const meta = document.getElementById("logMeta");
    const filename = todayFilename();
    document.getElementById("logFilename").textContent = filename;
    content.style.color = "";
    content.textContent = "Loading…";
    meta.textContent = "";
    try {
        const res = await fetch(`/api/admin/logs/${encodeURIComponent(filename)}?lines=500`, { headers: authHeaders(), cache: "no-store" });
        if (!res.ok) throw new Error(await apiError(res, "Failed to load the log"));
        const data = await res.json();
        if (!data.content) {
            content.textContent = "Nothing logged today yet.";
            return;
        }
        content.textContent = data.content;
        content.scrollTop = content.scrollHeight;
        meta.textContent = data.total_lines > 500 ? `Last 500 of ${data.total_lines.toLocaleString()} lines` : plural(data.total_lines, "line");
    } catch (err) {
        content.style.color = "var(--danger)";
        content.textContent = err.message;
    }
}

onAdminReady(loadTodayLog);
