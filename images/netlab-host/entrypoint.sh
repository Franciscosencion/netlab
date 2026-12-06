#!/bin/sh
# Start SSH and stay up; containerlab runs the lab's exec commands (addresses, bonds, routes) itself.
/usr/sbin/sshd
exec sleep infinity
