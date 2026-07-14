'use strict';

/*
 * Interaction-policy / semantic-locator lint for automation source.
 * Flags patterns that indicate brittle or forbidden techniques. Returns an
 * array of { rule, line, snippet } violations.
 */

const fs = require('fs');
const path = require('path');

const RULES = [
  { rule: 'no-nth-child', re: /:nth-child\b|:nth-of-type\b/, msg: 'positional CSS selector' },
  { rule: 'no-fixed-wait', re: /waitForTimeout\s*\(/, msg: 'fixed sleep (waitForTimeout)' },
  { rule: 'no-sleep-helper', re: /new Promise\s*\(\s*[^)]*setTimeout|(?:^|[^.\w])sleep\s*\(/, msg: 'ad-hoc sleep helper' },
  { rule: 'no-api-request-context', re: /\b(?:page|context|request)\s*\.\s*request\b|request\.newContext|APIRequestContext/, msg: 'Playwright API request context' },
  { rule: 'no-browser-storage', re: /localStorage|sessionStorage|indexedDB|document\.cookie/, msg: 'browser storage access' },
  { rule: 'no-direct-http', re: /\bfetch\s*\(|require\(['"](?:node:)?https?['"]\)|axios|got\(/, msg: 'direct HTTP request' },
  { rule: 'no-testid-business', re: /getByTestId|data-testid/, msg: 'test-id dependence' },
  { rule: 'no-fixture-internals', re: /seed(?:\.|-)hidden|fixtures\/server|\/api\/config/, msg: 'fixture-server internals access' },
];

// Lines that are pure comments are ignored so documentation can mention terms.
function isCommentLine(line) {
  const t = line.trim();
  return t.startsWith('//') || t.startsWith('*') || t.startsWith('/*');
}

function lintSource(source) {
  const violations = [];
  const lines = source.split(/\r?\n/);
  lines.forEach((line, idx) => {
    if (isCommentLine(line)) return;
    for (const r of RULES) {
      if (r.re.test(line)) {
        violations.push({ rule: r.rule, line: idx + 1, snippet: line.trim().slice(0, 120), msg: r.msg });
      }
    }
  });
  return violations;
}

function lintDir(dir) {
  const out = [];
  const walk = (d) => {
    for (const name of fs.readdirSync(d)) {
      const full = path.join(d, name);
      const st = fs.statSync(full);
      if (st.isDirectory()) walk(full);
      else if (name.endsWith('.js')) {
        for (const v of lintSource(fs.readFileSync(full, 'utf8'))) {
          out.push(Object.assign({ file: full }, v));
        }
      }
    }
  };
  walk(dir);
  return out;
}

module.exports = { lintSource, lintDir, RULES };
