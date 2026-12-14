/* The server renders each form and enforces the workflow. This script updates available starts and queue cards. */
document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-booking-form]").forEach(enhanceBooking);
    document.addEventListener("click", event => {
        const confirmation = event.target.closest("[data-confirm]");
        if (confirmation && !window.confirm(confirmation.dataset.confirm)) {
            event.preventDefault();
        }
        if (event.target.closest("[data-print]")) window.print();
    });
    if (document.querySelector("[data-refresh-region]")) {
        setInterval(refreshVisits, 12000);
        document.addEventListener("visibilitychange", refreshVisits);
        window.addEventListener("pageshow", event => {
            if (event.persisted) refreshVisits();
        });
    }
});

function enhanceBooking(form) {
    const {doctor, appointment_date: date, appointment_time: time, patient,
        consultation_type: visitType, payment_method: payment} = form.elements;
    const feedback = form.querySelector("[data-slot-feedback]");
    const submit = form.querySelector("[data-book-submit]");
    const fallback = form.querySelector("[data-load-times]");
    const summary = document.querySelector("[data-fee-summary]");
    const videoFeedback = form.querySelector("[data-video-feedback]");
    let active;
    const originalText = submit.textContent.trim();

    function syncPayment() {
        if (!payment || !visitType) return;
        const online = payment.querySelector('option[value="online"]');
        const clinic = payment.querySelector('option[value="clinic"]');
        const videoOption = visitType.querySelector('option[value="video"]');
        const {clinicFee, videoFee} = doctor.selectedOptions[0]?.dataset ?? {};
        videoOption.disabled = !online || !videoFee;
        if (videoOption.disabled && visitType.value === "video") visitType.value = "clinic";
        const video = visitType.value === "video";
        clinic.disabled = video;
        if (video) payment.value = "online";
        submit.textContent = payment.value === "online" ? "Continue to payment" : originalText;
        if (online && videoFeedback) {
            videoFeedback.textContent = !doctor.value ? "" : (
                videoFee ? "Video visits must be paid online." : "This doctor offers in-clinic visits only."
            );
        }
        if (summary) {
            const amount = video ? videoFee : clinicFee;
            const label = video ? "Video" : "In clinic";
            summary.querySelector("[data-fee]").textContent = amount ? label + " · PKR " + amount : "";
        }
    }

    async function updateTimes() {
        active?.abort();
        active = null;
        time.removeAttribute("aria-busy");
        const selected = time.value;
        time.replaceChildren(new Option("Choose a time", ""));
        time.disabled = submit.disabled = true;
        fallback.hidden = true;
        if (summary) {
            summary.querySelector("[data-doctor-details]").textContent = "";
            summary.querySelector("[data-doctor-name]").textContent = doctor.value ? doctor.selectedOptions[0].text : "Choose a doctor";
        }
        syncPayment();
        if (!doctor.value || !date.value) {
            feedback.textContent = "Select a doctor and date to see available times.";
            return;
        }

        const controller = new AbortController();
        active = controller;
        feedback.textContent = "Checking available times…";
        time.setAttribute("aria-busy", "true");
        const timeout = setTimeout(() => controller.abort(), 8000);
        const query = new URLSearchParams({doctor: doctor.value, date: date.value});
        if (patient?.value) query.set("patient", patient.value);
        try {
            const response = await fetch(form.dataset.slotsUrl + "?" + query, {signal: controller.signal});
            if (!response.ok) throw new Error("Slots unavailable");
            const fees = await response.json();
            if (active !== controller) return;
            const option = doctor.selectedOptions[0];
            option.dataset.clinicFee = fees.clinic_fee;
            option.dataset.videoFee = fees.video_fee || "";
            for (const start of fees.times) {
                time.add(new Option(fees.time_labels[start], start, false, start === selected));
            }
            time.disabled = submit.disabled = !fees.times.length;
            feedback.textContent = fees.times.length ? "" : (
                fees.on_leave ? "Doctor on leave for this date. Choose another date." : "No times are open. Choose another doctor or date."
            );
            syncPayment();
        } catch {
            if (active === controller) {
                feedback.textContent = "Available times could not be loaded. Try again below.";
                fallback.hidden = false;
            }
        } finally {
            clearTimeout(timeout);
            if (active === controller) time.removeAttribute("aria-busy");
        }
    }

    if (visitType) visitType.addEventListener("change", syncPayment);
    if (payment) payment.addEventListener("change", syncPayment);
    doctor.addEventListener("change", updateTimes);
    date.addEventListener("change", updateTimes);
    patient?.addEventListener("change", updateTimes);
    fallback.hidden = true;
    time.disabled = submit.disabled = time.options.length <= 1;
    if (time.disabled && !feedback.textContent.trim()) {
        feedback.textContent = doctor.value ? "No times are open for this doctor and date." : "Select a doctor and date to see available times.";
    }
    syncPayment();
}

// Refresh actions, notes and queue position from the same authorized server view.
let refreshing = false;
async function refreshVisits() {
    if (document.hidden || refreshing) return;
    refreshing = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
        const response = await fetch(location.href, {cache: "no-store", signal: controller.signal});
        if (response.redirected || [403, 404].includes(response.status)) {
            location.replace(response.url);
            return;
        }
        if (!response.ok) return;
        const snapshot = new DOMParser().parseFromString(await response.text(), "text/html");
        if (snapshot.body.dataset.account !== document.body.dataset.account) {
            location.reload();
            return;
        }
        document.querySelectorAll("[data-refresh-region]").forEach(region => {
            const updated = snapshot.querySelector('[data-refresh-region="' + region.dataset.refreshRegion + '"]');
            if (!updated) return;
            // Ignore Django's randomized CSRF masks to preserve focus on unchanged controls.
            const content = node => node.innerHTML.replace(/name="csrfmiddlewaretoken" value="[^"]+"/g, "");
            if (content(updated) !== content(region)) region.replaceWith(updated);
        });
    } catch {
        // Keep the last view while offline. The next poll retries.
    } finally {
        clearTimeout(timeout);
        refreshing = false;
    }
}

const reminders = document.querySelector("[data-reminders]");
if (reminders?.querySelector("[data-select-visits]")) {
    const all = reminders.querySelector("[data-select-visits]");
    const send = reminders.querySelector("[data-send-selected]");
    const choices = [...reminders.querySelectorAll('input[name="visits"]:enabled')];
    const syncSelection = () => {
        const count = choices.filter(box => box.checked).length;
        all.checked = count > 0 && count === choices.length;
        all.indeterminate = count > 0 && !all.checked;
        send.disabled = count === 0;
        send.textContent = count ? "Send selected reminders (" + count + ")" : "Send selected reminders";
    };
    reminders.querySelector("[data-select-label]").hidden = !choices.length;
    send.hidden = !choices.length;
    all.addEventListener("change", () => {
        choices.forEach(box => { box.checked = all.checked; });
        syncSelection();
    });
    choices.forEach(box => box.addEventListener("change", syncSelection));
    syncSelection();
}
