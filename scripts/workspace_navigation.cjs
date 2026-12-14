// Open an actual workspace disclosure before using its destination button.
async function reveal(page, label) {
  const button = page.getByTestId("stSidebar").locator('[data-testid="stButton"] button')
    .filter({hasText:new RegExp(label + "\\s*$")}).first();
  await button.waitFor({state:"attached"});
  await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
  // During a disclosure transition Streamlit can keep a closing group visible briefly.
  // Wait for a real hit target, including after the initial theme reload.
  const group = button.locator("xpath=ancestor::details[1]");
  for (let i=0; i<3; i++) {
    if (await group.count() && await group.getAttribute("open") === null)
      await group.locator("summary").first().click();
    try {
      await button.click({trial:true,timeout:2500});
      return;
    } catch(error) {
      if (error.name !== "TimeoutError" || i === 2) throw error;
    }
  }
}
module.exports = {reveal};
