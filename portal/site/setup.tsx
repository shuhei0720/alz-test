// 初期設定の画面の入り口。
import { mount } from "./mount";
import { SetupApp } from "./setup/SetupApp";
import "../src/styles/layout.css";
import "../src/styles/components.css";
import "../src/styles/requests.css";
import "./setup.css";

mount(<SetupApp />);
