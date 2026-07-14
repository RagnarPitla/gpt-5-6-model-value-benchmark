'use strict';

const test = require('node:test');
const assert = require('node:assert');
const path = require('path');
const { lintDir } = require('./helpers/lint.js');

const AUTOMATION_DIR = path.join(__dirname, '..', 'automation');

test('automation uses semantic locators and no forbidden interaction techniques', () => {
  const violations = lintDir(AUTOMATION_DIR);
  const summary = violations.map((v) => `${path.basename(v.file)}:${v.line} [${v.rule}] ${v.snippet}`).join('\n');
  assert.strictEqual(
    violations.length,
    0,
    `Interaction-policy violations found:\n${summary}\n\n` +
      'Use role/label/text locators, auto-waiting, and only user-visible interactions.',
  );
});
