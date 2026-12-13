// Open an actual workspace disclosure before using its destination button.
async function reveal(page, label) {
  const button = page.getByTestId("stSidebar").locator('[data-testid="stButton"] button')
    .filter({hasText:new RegExp(label + "\\s*$")}).first();
  await button.waitFor({state:"attached"});
  if (!await button.isVisible()) {
    const group = button.locator("xpath=ancestor::details[1]");
    if (await group.count() && await group.getAttribute("open") === null)
      await group.locator("summary").first().click();
  }
  await button.waitFor();
}
module.exports = {reveal};
