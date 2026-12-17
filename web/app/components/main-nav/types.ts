export type MainNavItem = {
  // [staffos] injection point -- see docs/staffos/injection-points.md
  key: string
  href: string
  label: string
  active: (pathname: string) => boolean
  icon: string
  activeIcon: string
}
