/** Enhance shared navigation, booking controls and account forms. */

document.addEventListener('DOMContentLoaded', () => {
    const header = document.querySelector('[data-clinic-header]');
    const menu = header?.querySelector('[data-menu-toggle]');
    if (menu) {
        const nav = document.getElementById(menu.getAttribute('aria-controls'));
        const compact = window.matchMedia('(max-width: 860px)');
        const hover = window.matchMedia('(hover: hover) and (pointer: fine)');
        const dropdowns = [...nav.querySelectorAll('.nav-disclosure')];
        const doctors = nav.querySelector('[data-doctor-menu]');
        const scrim = header.querySelector('.drawer-scrim');
        const background = document.querySelectorAll('#main-content, .clinic-footer, .clinic-brand, .hospital-book');
        let hoverTimer;
        /** Read the drawer state from the disclosure button. */
        const drawerOpen = () => menu.getAttribute('aria-expanded') === 'true';
        /** Update the disclosure, modal background and keyboard focus together. */
        const setDrawer = (open, restoreFocus = false) => {
            menu.setAttribute('aria-expanded', String(open));
            menu.setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
            header.dataset.menuOpen = String(open);
            scrim.hidden = !open;
            document.body.classList.toggle('drawer-open', open);
            background.forEach(element => { element.inert = open; });
            dropdowns.forEach(dropdown => { dropdown.open = false; });
            if (open) nav.querySelector('[data-close-drawer]').focus();
            else if (restoreFocus) menu.focus();
        };
        header.dataset.enhanced = 'true';
        menu.hidden = false;
        menu.addEventListener('click', () => setDrawer(!drawerOpen(), drawerOpen()));
        header.querySelectorAll('[data-close-drawer]').forEach(button =>
            button.addEventListener('click', () => setDrawer(false, true)));
        compact.addEventListener('change', () => setDrawer(false));
        dropdowns.forEach(dropdown => dropdown.addEventListener('toggle', () => {
            if (dropdown.open) dropdowns.filter(other => other !== dropdown).forEach(other => { other.open = false; });
        }));
        doctors.addEventListener('pointerenter', () => {
            clearTimeout(hoverTimer);
            if (!compact.matches && hover.matches) hoverTimer = setTimeout(() => { doctors.open = true; }, 140);
        });
        doctors.addEventListener('pointerleave', () => {
            clearTimeout(hoverTimer);
            if (!compact.matches && !doctors.contains(document.activeElement))
                hoverTimer = setTimeout(() => { doctors.open = false; }, 220);
        });
        nav.addEventListener('focusout', event => {
            if (!compact.matches) dropdowns.forEach(dropdown => {
                if (dropdown.contains(event.target) && !dropdown.contains(event.relatedTarget)) dropdown.open = false;
            });
        });
        document.addEventListener('pointerdown', event => {
            clearTimeout(hoverTimer);
            dropdowns.forEach(dropdown => {
                if (!dropdown.contains(event.target)) dropdown.open = false;
            });
        });
        document.addEventListener('keydown', event => {
            if (event.key === 'Escape') {
                clearTimeout(hoverTimer);
                const opened = dropdowns.find(dropdown => dropdown.open);
                if (opened) {
                    opened.open = false;
                    opened.querySelector('summary').focus();
                } else if (drawerOpen()) setDrawer(false, true);
            }
            if (event.key === 'Tab' && drawerOpen()) {
                const stops = [...nav.querySelectorAll('button, a, summary')].filter(el => el.checkVisibility ?
                    el.checkVisibility() : el.offsetHeight && !el.closest('details:not([open]) > :not(summary)'));
                const first = stops[0], last = stops[stops.length - 1];
                if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
                if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
            }
        });
        nav.addEventListener('click', event => {
            if (event.target.closest('a')) setDrawer(false);
        });
    }

    const smallFooter = window.matchMedia('(max-width: 620px)');
    /** Keep footer groups expanded on wide layouts and collapsible on narrow screens. */
    const arrangeFooter = () => document.querySelectorAll('.footer-group').forEach(group => { group.open = !smallFooter.matches; });
    smallFooter.addEventListener('change', arrangeFooter);
    arrangeFooter();
    document.querySelector('.footer-social')?.addEventListener('click', event => {
        if (event.target.closest('[aria-disabled="true"]')) event.preventDefault();
    });

    document.querySelectorAll('.rail-controls').forEach(controls => {
        const departments = document.getElementById(controls.querySelector('button').getAttribute('aria-controls'));
        if (!departments) return;
        const [previous, next] = controls.querySelectorAll('button');
        /** Disable each arrow when its specialty rail reaches that end. */
        const updateRail = () => {
            const end = departments.scrollWidth - departments.clientWidth;
            controls.hidden = end <= 2;
            previous.disabled = departments.scrollLeft <= 2;
            next.disabled = departments.scrollLeft >= end - 2;
        };
        /** Advance one viewport fraction while respecting reduced motion preferences. */
        const shift = direction => departments.scrollBy({
            left: direction * departments.clientWidth * .8,
            behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
        });
        previous.addEventListener('click', () => shift(-1));
        next.addEventListener('click', () => shift(1));
        departments.addEventListener('scroll', updateRail, { passive: true });
        new ResizeObserver(updateRail).observe(departments);
        updateRail();
    });

});
