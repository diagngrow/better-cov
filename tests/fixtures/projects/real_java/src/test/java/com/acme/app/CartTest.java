package com.acme.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class CartTest {
    @Test
    void emptyCartTotalsZero() {
        assertEquals(0, new Cart().total());
    }

    @Test
    void totalDoublesEachItem() {
        assertEquals(6, new Cart(3).total());
    }
}
