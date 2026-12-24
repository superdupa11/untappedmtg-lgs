/* The pairing, groups, rounds and playoff fields, on New Event and Run Event. */
// Groups are for a round robin, and rounds for Swiss. Several groups need a playoff to find a winner.
function pairingChanged(prefix) {
    const swiss = document.getElementById(`${prefix}Pairing`).value === "Swiss";
    document.getElementById(`${prefix}GroupsGroup`).style.display = swiss ? "none" : "";
    document.getElementById(`${prefix}RoundsGroup`).style.display = swiss ? "" : "none";
    const top = document.getElementById(`${prefix}Top`);
    const none = [...top.options].find(o => o.value === "0");
    none.disabled = !swiss && document.getElementById(`${prefix}Groups`).value !== "1";
    if (none.disabled && top.value === "0") top.value = "4";
}

function pairingValues(prefix) {
    const value = id => document.getElementById(prefix + id).value;
    const swiss = value("Pairing") === "Swiss";
    return {
        pairing: value("Pairing"),
        groupCount: swiss ? 1 : Number(value("Groups")),
        roundCount: swiss && value("Rounds") ? Number(value("Rounds")) : null,
        playoffSize: Number(value("Top")),
    };
}

for (const prefix of ["ev", "set"]) {
    if (document.getElementById(`${prefix}Pairing`)) pairingChanged(prefix);
}
