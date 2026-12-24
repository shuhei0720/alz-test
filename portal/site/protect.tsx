// main を保護する画面の入り口。
import { mount } from "./mount";
import { ProtectApp } from "./setup/ProtectApp";
import "../src/styles/layout.css";
import "../src/styles/components.css";
import "./setup.css";

mount(<ProtectApp />);
