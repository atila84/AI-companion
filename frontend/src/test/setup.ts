import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => cleanup());

// jsdom does not implement scrolling; the message list scrolls to the newest message.
Element.prototype.scrollIntoView = () => undefined;
