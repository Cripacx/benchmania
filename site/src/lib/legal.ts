/**
 * The person who runs the published website, named on the legal notice and as the controller in the privacy
 * policy. German law (§ 18 (1) MStV) asks every website that is not purely personal to name its provider with
 * a postal address.
 *
 * This describes the deployment at project.site_url, not the project: a fork that deploys the site replaces
 * these values with its own before publishing.
 */
export const operator = {
  name: 'Christopher Leson',
  street: 'Hirseweg 14',
  postalCode: '49413',
  city: 'Dinklage',
  country: 'Germany',
  email: 'contact@cleson.dev',
} as const;

/** Month and year of the last change to the privacy policy, shown at its end. */
export const privacyUpdated = 'November 2026';
