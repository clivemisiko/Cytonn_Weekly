import { createApp } from "vue";
import App from "./App.vue";
import { setFailureHandler } from "./lib/api";
import { raise } from "./lib/attention";
import { initAuth } from "./lib/auth";
import { router } from "./router";
import "./styles.css";

setFailureHandler(raise); // a failed write that names its problems: a dialog, or the page goes to the place

// Validate any saved token before mounting: the router guard needs auth.ready.
initAuth().finally(() => {
  createApp(App).use(router).mount("#app");
});
