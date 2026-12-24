/* The event type and set code fields (macros/event_limited.html), on New Event and Run Event. */
// A draft or sealed event needs a set code, and picks from the Limited formats if the store has any.
const eventFormatOptions = {};

function showLimitedFields(prefix) {
    const limited = document.getElementById(`${prefix}Type`).value !== "";
    const setCode = document.getElementById(`${prefix}SetCode`);
    document.getElementById(`${prefix}SetCodeGroup`).style.display = limited ? "" : "none";
    setCode.required = limited;
    setCode.disabled = !limited;

    const format = document.getElementById(`${prefix}Format`);
    const all = eventFormatOptions[prefix] ??= [...format.options];
    const picked = format.value;
    const fits = limited ? all.filter(o => o.dataset.limited === "1") : all;
    format.replaceChildren(...(fits.length ? fits : all));
    if ([...format.options].some(o => o.value === picked)) format.value = picked;
    else format.selectedIndex = 0;
}

function limitedChanged(prefix) {
    showLimitedFields(prefix);
    // New Event sets the match length from the format.
    document.getElementById(`${prefix}Format`).dispatchEvent(new Event("change", { bubbles: true }));
}

function limitedValues(prefix) {
    const limitedType = document.getElementById(`${prefix}Type`).value || null;
    return { limitedType, setCode: limitedType ? document.getElementById(`${prefix}SetCode`).value.trim() : null };
}

for (const prefix of ["ev", "set"]) {
    if (document.getElementById(`${prefix}Type`)) showLimitedFields(prefix);
}
