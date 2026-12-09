# Builds both static apps and serves them with nginx (port 8080, non-root).
# The ALB sends book.* and pms.* here; nginx picks the app by hostname.
FROM node:22-alpine AS build
ARG VITE_API_URL
ARG VITE_AUTH_MODE=cognito
ARG VITE_COGNITO_DOMAIN
ARG VITE_COGNITO_CLIENT_ID
# The hospital's name as patients see it on the booking site (and in Hindi, if it differs).
ARG VITE_HOSPITAL_NAME
ARG VITE_HOSPITAL_NAME_HI
WORKDIR /src
COPY booking-web/package.json booking-web/package-lock.json booking-web/
COPY pms-web/package.json pms-web/package-lock.json pms-web/
RUN cd booking-web && npm ci --no-audit --no-fund && cd ../pms-web && npm ci --no-audit --no-fund
COPY booking-web booking-web
COPY pms-web pms-web
RUN cd booking-web && npm run build && cd ../pms-web && npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine
# Origins for the Content-Security-Policy; the ECS task sets the real ones.
ENV API_ORIGIN="" API_WS_ORIGIN="" COGNITO_ORIGIN="" RECORDINGS_ORIGIN=""
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --from=build /src/booking-web/dist /usr/share/nginx/booking
COPY --from=build /src/pms-web/dist /usr/share/nginx/pms
EXPOSE 8080
