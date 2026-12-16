package com.clasificacion.platformapi.tenancy.exception;

import org.springframework.http.HttpStatus;

public class MemberException extends RuntimeException {
    private final HttpStatus status;

    public MemberException(HttpStatus status, String message) {
        super(message);
        this.status = status;
    }

    public HttpStatus status() {
        return status;
    }
}
