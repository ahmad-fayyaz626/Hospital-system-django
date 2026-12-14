const {chromium} = require("playwright-core");
const assert = require("node:assert/strict");
const path = require("node:path");
const origin = process.argv[2];
const issues = [];
let count = 0;

async function open(page, url) {
    const response = await page.goto(url);
    assert.equal(response.status(), 200, url);
}
async function login(browser, user) {
    const context = await browser.newContext({baseURL: origin});
    const page = await context.newPage();
    page.setDefaultTimeout(6500);
    page.on("pageerror", error => issues.push(String(error)));
    page.on("response", response => {
        if (response.status() >= 400) issues.push(response.status() + " " + response.url());
    });
    if (user) {
        await open(page, "/account/login/");
        await page.fill("#id_username", user + "@carepulse.example");
        await page.fill("#id_password", "CarePulseDemo!2026");
        await page.click("main button[type=submit]");
        await page.waitForSelector(".clinic-guest", {state:"detached"});
    }
    return page;
}
async function inspect(page, urls) {
    for (const url of urls) {
        await open(page, url);
        for (const width of [1440, 768, 360]) {
            await page.setViewportSize({width,height:900});
            const problems = await page.evaluate(async () => {
                await document.fonts.ready;
                const errors = [];
                if (document.documentElement.scrollWidth > innerWidth) errors.push("overflow");
                if (!document.querySelector("main h1")) errors.push("missing heading");
                if ([...document.images].some(i=>i.complete && !i.naturalWidth)) errors.push("broken image");
                if (document.body.innerText.match(/[{][{%]/)) errors.push("unrendered template");
                return errors;
            });
            for (const problem of problems) issues.push([url,width,problem]);
            if (process.env.CLINIC_SCREENSHOTS) {
                await page.screenshot({path:path.join(process.env.CLINIC_SCREENSHOTS,
                    "qa-" + url.replace(/[^a-z0-9]/gi,"_") + width + ".png"), fullPage:true});
            }
            count++;
        }
    }
}
async function run(browser) {
    const patient = await login(browser,"patient");
    const desk = await login(browser,"reception");
    const doctor = await login(browser,"doctor2");
    await open(patient,"/appointments/book/");
    await patient.selectOption("#id_doctor","2");
    await patient.selectOption("#id_appointment_time","23:59");
    await patient.fill("#id_reason","Browser check");
    await patient.click("[data-book-submit]");
    const slip = new URL(patient.url()).pathname;
    const history = await patient.context().newPage();
    await open(history, "/appointments/");
    const token = await patient.innerText(".slip-token strong");
    const csrf = await patient.inputValue("form[action$='/cancel/'] input[name=csrfmiddlewaretoken]");
    await desk.fill("#id_token",token);
    await desk.click(".desk-token-form button");
    await doctor.reload();
    await doctor.click("form[action$='/start/'] button");
    const complete = await doctor.getAttribute("a[href$='/complete/']","href");
    await inspect(doctor,[complete]);
    await doctor.fill("#id_notes","Browser follow-up");
    await doctor.click("main button[type=submit]");
    await doctor.waitForSelector("text=Consultation completed and notes saved.");
    await patient.bringToFront();
    await patient.waitForSelector('[data-state]:text("Completed")',{timeout:17000});
    const stale = await patient.locator("form[action$='/cancel/']").count();
    const post = await patient.request.post(slip+"cancel/",{form:{csrfmiddlewaretoken:csrf}});
    assert.match(await post.text(),/Only a booked, unstarted appointment can be cancelled/);
    console.log("Cancellation POST refused. Stale cancel controls:",stale);
    assert.equal(stale,0);
    await patient.waitForSelector("text=Browser follow-up");
    await history.bringToFront();
    await history.waitForSelector('[data-visit="6"] [data-state]:text("Completed")',{timeout:17000});
    await history.close();
    await patient.reload();
    assert.equal(await patient.innerText("[data-state]"),"Completed");
    await desk.fill("#cash-token",token);
    await desk.getByText("Look up fee",{exact:true}).click();
    desk.once("dialog", dialog=>dialog.accept());
    await desk.click(".desk-fee-result button");
    await patient.reload();
    assert.equal(await patient.innerText("[data-payment]"),"Paid at reception");
    const admin = await login(browser,"admin");
    const guest = await login(browser);
    await inspect(guest,["/","/?q=Sara","/doctors/1/","/questions/","/questions/?q=nomatch","/questions/1/","/questions/ask/","/reviews/","/account/login/","/account/signup/"]);
    await inspect(patient,[slip,"/reviews/visit/6/","/appointments/","/appointments/?view=archive","/appointments/book/?doctor=1","/appointments/1/","/appointments/payment/browser-test/","/account/profile/","/questions/?mine=1","/questions/1/"]);
    await inspect(await login(browser,"doctor"),["/doctor/","/doctor/hours/","/staff/patients/","/questions/","/questions/1/","/reviews/","/account/profile/"]);
    await inspect(desk,["/front-desk/","/front-desk/?mode=walk_in&patient=6","/front-desk/rebook/5/","/appointments/1/","/account/profile/"]);
    await inspect(admin,["/staff/","/staff/doctors/add/","/staff/doctors/1/edit/","/staff/doctors/1/hours/","/staff/doctors/1/timing/","/staff/receptionists/add/","/staff/patients/","/staff/specialties/","/staff/specialties/1/","/staff/reminders/","/appointments/1/reschedule/","/questions/","/questions/1/","/questions/1/moderate/","/questions/reply/answer/1/moderate/","/questions/reply/follow/1/moderate/","/reviews/"]);
    await open(admin,"/staff/reminders/");
    await admin.waitForSelector("text=patient@carepulse.example");
    await admin.check("[data-select-visits]");
    await admin.click("[data-send-selected]");
    await admin.waitForSelector("text=Emails sent: 1");
    await admin.waitForSelector("button[name=resend_visit]");
    await open(patient,slip);
    await patient.click("a[href$='/reviews/visit/6/']");
    await patient.selectOption("#id_rating","5");
    await patient.fill("#id_title","Browser review");
    await patient.fill("#id_comment","Helpful consultation");
    await patient.click("main button[type=submit]");
    await open(admin,"/reviews/");
    await admin.locator("form[action='/reviews/2/moderate/'] button[value=approved]").click();
    await open(guest,"/reviews/");
    await guest.waitForSelector("text=Browser review");
    await open(patient,"/questions/1/");
    await patient.fill("#id_message","Browser follow-up question");
    await patient.getByText("Publish follow-up",{exact:true}).click();
    const sara = await login(browser,"doctor");
    await open(sara,"/questions/1/");
    await sara.waitForSelector("text=Browser follow-up question");
    await sara.fill("#id_answer","Browser answer");
    await sara.getByText("Publish reply",{exact:true}).click();
    await patient.reload();
    await patient.waitForSelector("text=Browser answer");
    await open(sara,"/doctor/hours/");
    await sara.click("[data-day-set=all]");
    await sara.fill("[data-first-start]", "11:00");
    await sara.fill("[data-last-start]", "12:00");
    await sara.click("[data-apply-starts]");
    assert.match(await sara.innerText("[data-bulk-feedback]"),/7 days/);
    await sara.getByText("Save weekly hours",{exact:true}).click();
    await sara.waitForSelector("text=Weekly booking hours saved.", {state:"attached"});
    await sara.waitForSelector("[data-day-summary]:text('12:00 PM')");
    await open(guest,"/");
    await guest.setViewportSize({width:360,height:800});
    await guest.click("[data-menu-toggle]");
    assert.equal(await guest.getAttribute("[data-menu-toggle]","aria-expanded"),"true");
    await guest.keyboard.press("Escape");
    assert.equal(await guest.getAttribute("[data-menu-toggle]","aria-expanded"),"false");
    await open(patient,"/appointments/book/");
    await patient.route("**/appointments/slots/**", route=>route.abort());
    await patient.selectOption("#id_doctor","1");
    await patient.waitForSelector("[data-load-times]:visible");
    await patient.unroute("**/appointments/slots/**");
    await patient.click("[data-load-times]");
    await patient.waitForSelector("[data-booking-form]");
    await patient.context().clearCookies();
    await open(patient,slip);
    assert.equal(new URL(patient.url()).pathname,"/account/login/");
    await open(guest,"/account/signup/");
    await guest.fill("#id_full_name","Browser Patient");
    await guest.fill("#id_phone","1234567890");
    await guest.fill("#id_email","browser@carepulse.example");
    await guest.fill("#id_password1","Browser-test!902");
    await guest.fill("#id_password2","Browser-test!902");
    await guest.click("main button[type=submit]");
    await guest.fill("#id_username","browser@carepulse.example");
    await guest.fill("#id_password","Browser-test!902");
    await guest.click("main button[type=submit]");
    await guest.waitForSelector("text=No appointments in this view.");
    await open(guest,"/account/profile/");
    await guest.fill("#id_full_name","New Browser Patient");
    await guest.getByText("Save profile",{exact:true}).click();
    await guest.reload();
    assert.equal(await guest.inputValue("#id_full_name"),"New Browser Patient");
    await open(admin,"/django-admin/");
    for (const url of await admin.locator("#content-main a[href^='/django-admin/clinic/']").evaluateAll(
        links=>links.map(link=>link.pathname).filter(url=>!url.endsWith("/add/")))) {
        await open(admin,url);
    }
    console.log(count,"page/viewport checks", issues);
    assert.deepEqual(issues,[]);
}
(async()=>{
    const browser = await chromium.launch({channel:"chrome"});
    try {await run(browser);} finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
