/* Admin → Backups (admin_backups.html): the nightly backups, making one now, and downloading one. */

const BACKUPS_URL = "/api/admin/backups";
const BACKUP_KINDS = { nightly: "Nightly", manual: "Made by hand" };
let backupPoll = null;
let downloadingName = null;

function fileSize(bytes) {
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function showBackupStatus(s) {
    if (!s) return setNote("backupStatus", "");
    if (s.state === "waiting" || s.state === "running") return setNote("backupStatus", `${s.message}…`);
    const failed = s.state !== "succeeded";
    setNote("backupStatus", `${s.message} (${shortDateTime(s.updatedAt)})`, failed ? "var(--danger)" : "");
}

async function loadBackups() {
    clearTimeout(backupPoll);
    try {
        const res = await fetch(BACKUPS_URL, { headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res, "Couldn't load the backups"));
        const data = await res.json();
        document.getElementById("backupsOff").hidden = data.available;
        document.getElementById("backupsOn").hidden = !data.available;
        if (!data.available) return;
        document.getElementById("backupsBody").innerHTML = data.backups.map(b => `
            <tr>
                <td class="cell-title">${escHtml(shortDateTime(b.createdAt))}</td>
                <td>${escHtml(BACKUP_KINDS[b.kind] || b.kind)}</td>
                <td data-label="Database">${fileSize(b.sizeBytes)}</td>
                <td class="cell-actions"><button class="btn btn-secondary btn-sm" data-name="${escHtml(b.name)}" data-on-click="openDownload" data-args='["$data.name"]'>Download</button></td>
            </tr>`).join("");
        document.getElementById("backupsEmpty").hidden = data.backups.length > 0;
        document.getElementById("lastDownload").textContent = data.lastDownloadAt
            ? `Last downloaded ${shortDateTime(data.lastDownloadAt)}.` : "Nobody has downloaded one yet.";
        document.getElementById("backUpNowBtn").disabled = data.busy;
        showBackupStatus(data.status);
        if (data.busy) backupPoll = setTimeout(loadBackups, 2000);
    } catch (err) {
        toast(err.message, "error");
    }
}

async function backUpNow() {
    document.getElementById("backUpNowBtn").disabled = true;
    try {
        const res = await fetch(BACKUPS_URL, { method: "POST", headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res, "Couldn't start a backup"));
    } catch (err) {
        toast(err.message, "error");
    }
    loadBackups();
}

function openDownload(name) {
    downloadingName = name;
    document.getElementById("downloadError").textContent = "";
    document.getElementById("backup-password").value = "";
    document.getElementById("downloadModal").classList.add("open");
    document.getElementById("backup-password").focus();
}

function closeDownload() {
    document.getElementById("downloadModal").classList.remove("open");
    document.getElementById("backup-password").value = "";
}

async function downloadBackup(event) {
    event.preventDefault();
    const button = document.getElementById("downloadBtn");
    const error = document.getElementById("downloadError");
    error.textContent = "";
    button.disabled = true;
    button.textContent = "Downloading…";
    try {
        const res = await fetch(`${BACKUPS_URL}/${encodeURIComponent(downloadingName)}/download`, {
            method: "POST", headers: authHeaders(),
            body: JSON.stringify({ password: document.getElementById("backup-password").value }),
        });
        if (!res.ok) throw new Error(await apiError(res, "The download failed"));
        // A download that breaks off part-way throws here, so half a backup is never saved.
        const url = URL.createObjectURL(await res.blob());
        const link = document.createElement("a");
        link.href = url;
        link.download = (res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "backup.zip";
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
        closeDownload();
        toast("Backup downloaded. Keep it somewhere safe.", "success");
        loadBackups();
    } catch (err) {
        error.textContent = err instanceof TypeError ? "The download broke off. Try again." : err.message;
    } finally {
        button.disabled = false;
        button.textContent = "Download";
    }
}

onAdminReady(() => {
    document.getElementById("downloadForm").addEventListener("submit", downloadBackup);
    loadBackups();
});
