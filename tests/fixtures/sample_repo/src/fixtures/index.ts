import { test as base } from '@playwright/test';
import { LoginPage } from '../pages/LoginPage';
import { SearchPage } from '../pages/SearchPage';
import { BookingApiClient } from '../api/BookingApiClient';

export const test = base.extend<{ loginPage: LoginPage; searchPage: SearchPage; loggedIn: SearchPage; api: BookingApiClient }>({
  loginPage: async ({ page }, use) => use(new LoginPage(page)),
  searchPage: async ({ page }, use) => use(new SearchPage(page)),
  loggedIn: async ({ loginPage, searchPage }, use) => {
    await use(searchPage);
  },
  api: async ({ request }, use) => use(new BookingApiClient(request)),
});
