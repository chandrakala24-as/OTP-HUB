// Entry point: set up what must exist before any screen loads, then hand over to Expo Router.
import "./src/lib/polyfills";
// Defines the background push task at module scope, as expo-task-manager requires.
import "./src/lib/background";
import "expo-router/entry";
