const examples = document.querySelector('[data-examples]');
const selector = examples.querySelector('.example-selector');
const tabs = Array.from(selector.querySelectorAll('button'));

function selectExample(selectedTab) {
  for (const tab of tabs) {
    const selected = tab === selectedTab;
    tab.setAttribute('aria-selected', String(selected));
    tab.tabIndex = selected ? 0 : -1;
    document.getElementById(tab.dataset.example).hidden = !selected;
  }
}

selector.setAttribute('role', 'tablist');
for (const tab of tabs) {
  const panel = document.getElementById(tab.dataset.example);
  panel.setAttribute('role', 'tabpanel');
  panel.setAttribute('aria-labelledby', tab.id);
  panel.tabIndex = 0;
  tab.setAttribute('role', 'tab');
  tab.setAttribute('aria-controls', panel.id);
  tab.addEventListener('click', () => selectExample(tab));
}

selector.addEventListener('keydown', (event) => {
  const index = tabs.indexOf(event.target);
  if (index === -1) return;

  const keyboardTargets = {
    ArrowLeft: tabs[(index - 1 + tabs.length) % tabs.length],
    ArrowRight: tabs[(index + 1) % tabs.length],
    Home: tabs[0],
    End: tabs[tabs.length - 1],
  };
  if (!Object.hasOwn(keyboardTargets, event.key)) return;

  event.preventDefault();
  const nextTab = keyboardTargets[event.key];
  selectExample(nextTab);
  nextTab.focus();
});

selectExample(tabs[0]);
examples.dataset.enhanced = '';
selector.hidden = false;

const status = document.getElementById('copy-status');
for (const button of document.querySelectorAll('[data-copy]')) {
  const code = document.getElementById(button.dataset.copy);
  let resetLabel;
  button.hidden = false;
  button.addEventListener('click', async () => {
    clearTimeout(resetLabel);
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = 'Copied';
      status.textContent = 'Copied to clipboard.';
    } catch {
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(code);
      selection.removeAllRanges();
      selection.addRange(range);
      button.textContent = 'Selected';
      status.textContent = 'Text selected. Use your system copy shortcut.';
    }
    resetLabel = setTimeout(() => {
      button.textContent = 'Copy';
      status.textContent = '';
    }, 2500);
  });
}
