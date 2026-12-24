/* Event handlers without inline script (Tududi 171). The CSP's script-src has no 'unsafe-inline',
   so the browser runs no onclick="…" attribute. Markup names its handler instead:

     <button data-on-click="toggleTheme">                 toggleTheme()
     <select data-on-change="navToCategory" data-args='["$value"]'>
     <form data-on-submit="NewDeck.submit" data-args='["$event"]'>

   data-on-click, -change, -input, -submit and -keydown name a function on window ("NewDeck.close"
   looks up window.NewDeck, then calls its close with this = NewDeck). data-args is a JSON array:
   "$el" is the element, "$event" the event, "$value" and "$checked" the element's value and
   checked state, and "$data.x" its data-x; anything else is passed as is. In a template, build it with tojson inside single quotes:
   data-args='{{ [id, name] | tojson }}' (tojson escapes the quote).

   Extras:
     data-prevent              calls preventDefault() first
     data-self-only            runs only when the event's target is the element itself
     data-on-enter="fn"        on Enter in the element: preventDefault(), then fn
     data-stop-propagation     the event goes no further (no handler above it, no later listener)
     <img data-hide-on-error>  hidden if it fails to load

   One listener per event type on document, added here in <head> before any page script, walks
   from the target up the way inline handlers bubble. When a handler stops propagation it also
   stops the listeners other scripts added to document after this one, as an inline handler's
   stopPropagation() kept the event from reaching document at all. */
(function () {
    "use strict";

    function lookup(path) {
        return path.split(".").reduce((o, key) => (o == null ? undefined : o[key]), window);
    }

    function argsFor(el, event) {
        const raw = el.getAttribute("data-args");
        if (!raw) return [];
        return JSON.parse(raw).map(arg => {
            if (arg === "$el") return el;
            if (arg === "$event") return event;
            if (arg === "$value") return el.value;
            if (arg === "$checked") return el.checked;
            if (typeof arg === "string" && arg.startsWith("$data.")) return el.dataset[arg.slice(6)];
            return arg;
        });
    }

    function run(el, attr, event) {
        if (el.hasAttribute("data-self-only") && event.target !== el) return;
        if (el.hasAttribute("data-prevent")) event.preventDefault();
        const name = el.getAttribute(attr);
        const dot = name.lastIndexOf(".");
        const owner = dot < 0 ? window : lookup(name.slice(0, dot));
        const fn = owner == null ? undefined : owner[name.slice(dot + 1)];
        if (typeof fn !== "function") {
            console.error(`${attr}="${name}": no such function`);
            return;
        }
        fn.apply(owner, argsFor(el, event));
    }

    function startOf(event) {
        const t = event.target;
        return t instanceof Element ? t : (t && t.parentElement) || null;
    }

    function dispatch(type, event) {
        const attr = "data-on-" + type;
        for (let el = startOf(event); el; el = el.parentElement) {
            if (el.hasAttribute(attr)) run(el, attr, event);
            if (event.cancelBubble || (type === "click" && el.hasAttribute("data-stop-propagation"))) {
                event.stopImmediatePropagation();
                return;
            }
        }
    }

    ["click", "change", "input", "submit", "keydown"].forEach(type =>
        document.addEventListener(type, event => dispatch(type, event)));

    document.addEventListener("keydown", event => {
        if (event.key !== "Enter") return;
        const el = startOf(event);
        const target = el && el.closest("[data-on-enter]");
        if (!target) return;
        event.preventDefault();
        run(target, "data-on-enter", event);
    });

    function hideBroken(img) { img.style.display = "none"; }
    document.addEventListener("error", event => {
        const el = event.target;
        if (el instanceof HTMLImageElement && el.hasAttribute("data-hide-on-error")) hideBroken(el);
    }, true);
    // An image can fail before this script's listener exists only if it was parsed first, which a
    // <head> script prevents; this catches any that slipped by anyway.
    document.addEventListener("DOMContentLoaded", () => {
        document.querySelectorAll("img[data-hide-on-error]").forEach(img => {
            if (img.complete && img.naturalWidth === 0 && img.getAttribute("src")) hideBroken(img);
        });
    });
})();

/* Rows and cards that open a page on click: data-on-click="goToHref" data-args='["$el"]' with a
   data-href. */
function goToHref(el) {
    window.location.href = el.dataset.href;
}
