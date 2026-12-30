# MySQL for the online version, with our scripts inside. See docs/online.md.
FROM mysql:26.7.0
COPY . /database
ENTRYPOINT ["bash", "/database/start_online.sh"]
# The host charges for memory, so these settings use less than the default ones. Leave the binary log
# on: without it, this MySQL version sometimes saves 0 instead of NULL as the user in Booking_Log.
CMD ["mysqld", "--performance-schema=OFF", "--innodb-buffer-pool-size=64M"]
