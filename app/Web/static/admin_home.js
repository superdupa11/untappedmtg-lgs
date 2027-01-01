/* Admin home (admin_home.html): what's waiting, and every section. */

// Links like /admin#orders opened a tab when the admin was one page. Each tab is its own page now.
const OLD_ADMIN_TABS = {
    settings: "settings", users: "users", logs: "logs", gameformats: "formats", sync: "maintenance", docs: "docs",
};
if (OLD_ADMIN_TABS[location.hash.slice(1)]) location.replace(`/admin/${OLD_ADMIN_TABS[location.hash.slice(1)]}`);

function showNeed(id, name, sub) {
    const el = document.getElementById(id);
    el.querySelector(".admin-link-name").textContent = name;
    if (sub) el.querySelector(".admin-link-sub").textContent = sub;
    el.hidden = false;
}

function centralNeed(c) {
    if (c.enabled && !c.registered) return ["Central Sync is on, but this store isn't registered", "Register it with Central to start syncing"];
    if (c.pendingApproval) return ["Central hasn't approved this store yet", "Syncing starts once it does"];
    if (c.quiet) {
        return [c.lastRunAt ? `Central Sync hasn't run in ${c.quietAfterHours} hours` : "Central Sync hasn't run yet",
                "Check its settings, or sync now"];
    }
    if (c.failing.length) {
        return [`Central Sync keeps failing: ${c.failing.map(f => f.label).join(", ")}`,
                `Since ${shortDateTime(c.failing[0].since)}. The log has the error`];
    }
    return null;
}

function loadNeedsYou(s) {
    document.getElementById("needsLoading").hidden = true;
    if (!s) {
        document.getElementById("needsYouMeta").textContent = "Couldn't load these";
        return;
    }
    let waiting = 0;
    if (s.accountRequests) {
        showNeed("needsAccounts", s.accountRequests === 1 ? "1 person is waiting for an account" : `${s.accountRequests} people are waiting for an account`);
        waiting++;
    }
    const central = s.central && centralNeed(s.central);
    if (central) {
        showNeed("needsCentral", ...central);
        waiting++;
    }
    if (s.backup && s.backup.overdue) {
        showNeed("needsBackup", "Keep a copy of this site somewhere else", s.backup.lastDownloadAt
            ? `A backup was last downloaded ${new Date(s.backup.lastDownloadAt).toLocaleDateString()}`
            : "Its backups are only on the server so far. Download one");
        waiting++;
    }
    document.getElementById("needsClear").hidden = waiting > 0;
    document.getElementById("needsYouMeta").textContent = waiting ? plural(waiting, "thing") : "";
}

onAdminReady(async () => {
    const user = localStorage.getItem("authUser");
    document.getElementById("adminSubtitle").textContent = user ? `Signed in as ${user}` : "";
    const s = await adminSummary();
    loadNeedsYou(s);
});
