// Adds the Firebase config only when it exists, so the app still builds (with push off) before
// Firebase is set up. On EAS, upload google-services.json as a file variable named
// GOOGLE_SERVICES_JSON; locally, put it next to this file.
const fs = require("node:fs");

module.exports = ({ config }) => {
  const googleServicesFile = process.env.GOOGLE_SERVICES_JSON || "./google-services.json";
  if (!fs.existsSync(googleServicesFile)) return config;
  return { ...config, android: { ...config.android, googleServicesFile } };
};
