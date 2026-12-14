const verification = document.querySelector("[data-verify]");

if (verification) {
    const form = verification.querySelector("[data-payment-actions]");
    const payload = new FormData(form);
    payload.set("action", "refresh");

    // The status card is rendered by Django after verification with Stripe.
    // A return URL alone never confirms an appointment.
    fetch(location.href, {method: "POST", body: payload, cache: "no-store"})
        .then(response => {
            if (!response.ok || response.redirected) throw new Error("Could not verify payment");
            return response.text();
        })
        .then(html => {
            const page = new DOMParser().parseFromString(html, "text/html");
            const updated = page.querySelector(".payment-layout");
            if (!updated) throw new Error("Missing payment status");
            document.querySelector(".payment-layout").replaceWith(updated);
            const title = updated.querySelector("#payment-title");
            title.tabIndex = -1;
            title.focus({preventScroll: true});
        })
        .catch(() => {
            verification.querySelector("[data-verification-error]").hidden = false;
            verification.querySelector(".payment-progress").hidden = true;
        });
}
