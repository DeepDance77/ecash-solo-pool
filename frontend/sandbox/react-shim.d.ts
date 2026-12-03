// NUR fuer die Entwicklungsumgebung ohne Netzwerk: kleine Teilmenge der React-Typen, damit `tsc` den Code pruefen kann.
// Im echten Projekt kommen die offiziellen Typen aus @types/react (npm install); dort wird diese Datei NICHT benutzt
// (`npm run typecheck` nutzt tsconfig.json, nicht tsconfig.sandbox.json). HTML-Attribute sind hier absichtlich `any`.
declare module "react" {
  export type Key = string | number;
  export interface ReactElement { type: unknown; props: unknown; key: Key | null }
  export type ReactNode = string | number | boolean | null | undefined | ReactElement | readonly ReactNode[];
  export type FC<P = {}> = (props: P) => ReactNode;
  export type PropsWithChildren<P = {}> = P & { children?: ReactNode };
  export type Dispatch<A> = (value: A) => void;
  export type SetStateAction<S> = S | ((prev: S) => S);
  export function useState<S>(initial: S | (() => S)): [S, Dispatch<SetStateAction<S>>];
  export function useEffect(effect: () => void | (() => void), deps?: readonly unknown[]): void;
  export function useMemo<T>(factory: () => T, deps: readonly unknown[]): T;
  export function useCallback<T extends (...args: any[]) => any>(cb: T, deps: readonly unknown[]): T;
  export function useRef<T>(initial: T): { current: T };
  export function useReducer<S, A>(reducer: (s: S, a: A) => S, initial: S): [S, Dispatch<A>];
  export interface Context<T> { Provider: FC<{ value: T; children?: ReactNode }>; }
  export function createContext<T>(def: T): Context<T>;
  export function useContext<T>(ctx: Context<T>): T;
  export interface SyntheticEvent<T = Element> { target: EventTarget & T; currentTarget: EventTarget & T; preventDefault(): void; stopPropagation(): void }
  export type ChangeEvent<T = Element> = SyntheticEvent<T>;
  export type FormEvent<T = Element> = SyntheticEvent<T>;
  export type MouseEvent<T = Element> = SyntheticEvent<T>;
  export type KeyboardEvent<T = Element> = SyntheticEvent<T> & { key: string };
  export const Fragment: unique symbol;
  export function StrictMode(p: { children?: ReactNode }): ReactElement;
  export function createElement(type: unknown, props?: unknown, ...children: ReactNode[]): ReactElement;
}
declare module "react/jsx-runtime" {
  import type { ReactElement, Key } from "react";
  export namespace JSX {
    type Element = ReactElement;
    interface IntrinsicElements { [tag: string]: any }
    interface IntrinsicAttributes { key?: Key | null }
    interface ElementChildrenAttribute { children: {} }
  }
  export function jsx(type: unknown, props: unknown, key?: Key): ReactElement;
  export function jsxs(type: unknown, props: unknown, key?: Key): ReactElement;
  export const Fragment: unique symbol;
}
declare module "react-dom/client" {
  import type { ReactNode } from "react";
  export function createRoot(el: Element | DocumentFragment): { render(n: ReactNode): void; unmount(): void };
}
declare module "react-dom/server" {
  import type { ReactNode } from "react";
  export function renderToString(n: ReactNode): string;
  export function renderToStaticMarkup(n: ReactNode): string;
}
